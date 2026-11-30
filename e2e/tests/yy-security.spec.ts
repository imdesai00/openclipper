import { BrowserContext, Page, expect, test } from '@playwright/test';

// What a browser (or an attacker's browser) can observe about the running stack: headers, CORS, cookies and storage.
const ADMIN = { email: 'ada@example.com', password: 'correct horse battery' };

test.describe.configure({ mode: 'serial' });

let ctx: BrowserContext;
let page: Page;

test.beforeAll(async ({ browser }) => {
  ctx = await browser.newContext();
  page = await ctx.newPage();
  await page.goto('/login');
  await page.getByLabel('Email').fill(ADMIN.email);
  await page.getByLabel('Password').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible();
});

test.afterAll(async () => {
  await ctx.close();
});

test('the app and the API send the security headers, and do not announce their version', async () => {
  for (const path of ['/', '/api/v1/health/live']) {
    const r = await page.request.get(path);
    const h = r.headers();
    expect(h['x-content-type-options'], path).toBe('nosniff');
    expect(h['x-frame-options'], path).toBe('DENY');
    expect(h['referrer-policy'], path).toBe('no-referrer');
    expect(h['content-security-policy'], path).toContain("frame-ancestors 'none'");
    expect(h['permissions-policy'], path).toContain('camera=()');
    expect(h['server'] ?? '', `${path} must not show a version`).not.toMatch(/\d/);
  }
  const home = await page.request.get('/');
  expect(home.headers()['content-security-policy']).toContain("default-src 'self'"); // the app itself cannot load foreign scripts
  expect(home.headers()['content-security-policy']).not.toContain("'unsafe-eval'");
  expect(home.headers()['cross-origin-opener-policy']).toBe('same-origin');
});

test('the API documentation and schema are not published', async () => {
  for (const path of ['/api/docs', '/api/openapi.json', '/api/redoc']) {
    expect((await page.request.get(path)).status(), path).toBe(404);
  }
});

test('another website cannot read the API from a browser', async () => {
  const pre = await page.request.fetch('/api/v1/projects', {
    method: 'OPTIONS',
    headers: { Origin: 'https://evil.example', 'Access-Control-Request-Method': 'GET', 'Access-Control-Request-Headers': 'authorization' },
  });
  expect(pre.headers()['access-control-allow-origin'] ?? '').not.toContain('evil.example');
  expect(pre.headers()['access-control-allow-origin'] ?? '').not.toBe('*');
  const simple = await page.request.get('/api/v1/health/live', { headers: { Origin: 'https://evil.example' } });
  expect(simple.headers()['access-control-allow-origin'] ?? '').not.toContain('evil.example');
});

test('the refresh cookie cannot be read by scripts, and no credential is kept in page storage', async () => {
  const cookies = await ctx.cookies();
  const refresh = cookies.find((c) => c.name === 'oc_refresh');
  expect(refresh, 'the refresh cookie').toBeTruthy();
  expect(refresh!.httpOnly).toBe(true);
  expect(refresh!.sameSite).toBe('Strict');
  expect(refresh!.path).toBe('/api/v1/auth'); // sent only to the sign-in endpoints, never with ordinary requests
  expect(cookies.filter((c) => !c.httpOnly).map((c) => c.name)).toEqual([]); // nothing script-readable at all

  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(stored).not.toMatch(/eyJ[\w-]{10,}\.[\w-]{10,}\./); // no access token
  expect(stored).not.toMatch(/ocp_[\w-]{20,}/); // no API token
  expect(stored.toLowerCase()).not.toContain('password');
});

test('a signed media link stops working when its token is tampered with', async () => {
  const projects = await page.evaluate(async () => {
    const t = await (await fetch('/api/v1/auth/refresh', { method: 'POST', headers: { 'X-OpenClipper-Client': 'web' } })).json();
    return t.access_token as string;
  });
  const list = await page.request.get('/api/v1/projects', { headers: { Authorization: `Bearer ${projects}` } });
  expect(list.status()).toBe(200);
  const noToken = await page.request.get('/api/v1/media/00000000-0000-4000-8000-000000000000');
  expect([401, 403, 404, 422]).toContain(noToken.status()); // never a file
  const forged = await page.request.get('/api/v1/media/00000000-0000-4000-8000-000000000000?t=eyJhbGciOiJIUzI1NiJ9.e30.forged');
  expect([401, 403]).toContain(forged.status());
});

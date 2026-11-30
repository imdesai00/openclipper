import AxeBuilder from '@axe-core/playwright';
import { BrowserContext, Page, expect, test } from '@playwright/test';

// API tokens in a real browser, then used against the real API: what a token can and cannot do, and the two-step delete.
const ADMIN = { email: 'ada@example.com', password: 'correct horse battery' };

test.describe.configure({ mode: 'serial' });

let ctx: BrowserContext;
let page: Page;
const problems: string[] = [];
let readToken = '';
let fullToken = '';

async function a11y(p: Page, label: string): Promise<void> {
  const r = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  const msg = r.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0]?.target}`).join('\n');
  expect(r.violations, `${label} accessibility violations:\n${msg}`).toEqual([]);
}

const auth = (t: string) => ({ Authorization: `Bearer ${t}` });

async function makeToken(name: string, scopes: string[]): Promise<string> {
  await page.getByLabel('Name (so you know what it is for)').fill(name);
  for (const s of ['Read', 'Write', 'Delete']) {
    const box = page.getByRole('checkbox', { name: new RegExp(`^${s}:`) });
    if (scopes.includes(s.toLowerCase())) await box.check();
    else await box.uncheck();
  }
  await page.getByRole('button', { name: 'Make token' }).click();
  const tok = page.getByLabel('Token', { exact: true });
  await expect(tok).toBeVisible();
  return await tok.inputValue();
}

test.beforeAll(async ({ browser }) => {
  ctx = await browser.newContext({ viewport: { width: 1300, height: 1000 } });
  page = await ctx.newPage();
  page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error' && /Content Security Policy|Refused to/i.test(m.text())) problems.push(m.text());
  });
  await page.goto('/login');
  await page.getByLabel('Email').fill(ADMIN.email);
  await page.getByLabel('Password').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible();
});

test.afterAll(async () => {
  await ctx.close();
});

test('make a read-only token: it is shown once, with a ready configuration', async () => {
  await page.getByRole('link', { name: 'API tokens' }).click();
  await expect(page.getByRole('heading', { name: 'API tokens', level: 1 })).toBeVisible();
  await expect(page.getByText('No tokens yet.')).toBeVisible();
  await a11y(page, 'tokens page, empty');

  readToken = await makeToken('e2e read only', ['read']);
  expect(readToken).toMatch(/^ocp_[A-Za-z0-9_-]{30,}$/);
  const cfg = JSON.parse(await page.getByLabel('Configuration').inputValue());
  expect(cfg.mcpServers.openclipper.env.OPENCLIPPER_TOKEN).toBe(readToken);
  expect(cfg.mcpServers.openclipper.args).toContain('stdio');
  await expect(page.getByText('It will not be shown again')).toBeVisible();
  await a11y(page, 'tokens page with a new token');
});

test('the read-only token reads, but cannot write, reach accounts, or make tokens', async () => {
  const ok = await page.request.get('/api/v1/projects', { headers: auth(readToken) });
  expect(ok.status()).toBe(200);
  const write = await page.request.post('/api/v1/projects', { headers: auth(readToken), data: { name: 'nope' } });
  expect(write.status()).toBe(403);
  expect((await write.json()).code).toBe('insufficient_scope');
  for (const [method, path] of [['get', '/api/v1/users'], ['get', '/api/v1/auth/me'], ['get', '/api/v1/providers']] as const) {
    const r = await page.request[method](path, { headers: auth(readToken) });
    expect([r.status(), (await r.json()).code], path).toEqual([403, 'not_available_to_tokens']);
  }
  const mint = await page.request.post('/api/v1/tokens', { headers: auth(readToken), data: { name: 'x', scopes: ['read'] } });
  expect(mint.status()).toBe(403); // a token cannot make tokens
  const bad = await page.request.get('/api/v1/projects', { headers: auth('ocp_' + 'x'.repeat(43)) });
  expect(bad.status()).toBe(401);
});

test('once dismissed the token is gone from the page, and the list shows only its start and when it was used', async () => {
  await page.getByRole('button', { name: 'I have saved it' }).click();
  await expect(page.getByLabel('Token', { exact: true })).toHaveCount(0);
  expect(await page.content()).not.toContain(readToken);
  await page.reload();
  const row = page.getByRole('list', { name: 'Your tokens' }).getByRole('listitem').filter({ hasText: 'e2e read only' });
  await expect(row).toContainText('Active');
  await expect(row).toContainText('read');
  await expect(row).toContainText('last used'); // the calls above are on record
  expect(await page.content()).not.toContain(readToken);
  await a11y(page, 'tokens page with a token listed');
});

test('a token cannot delete a project in one call; two steps do it', async () => {
  fullToken = await makeToken('e2e full', ['read', 'write', 'delete']);
  const made = await page.request.post('/api/v1/projects', { headers: auth(fullToken), data: { name: 'Doomed' } });
  expect(made.status()).toBe(201);
  const id = (await made.json()).id as string;

  const one = await page.request.delete(`/api/v1/projects/${id}`, { headers: auth(fullToken), data: { confirm_name: 'Doomed' } });
  expect([one.status(), (await one.json()).code]).toEqual([403, 'confirmation_required']);
  expect((await page.request.get(`/api/v1/projects/${id}`, { headers: auth(fullToken) })).status()).toBe(200); // still there

  const ask = await page.request.post('/api/v1/confirmations', { headers: auth(fullToken), data: { action: 'delete_project', target_id: id } });
  expect(ask.status()).toBe(201);
  const step = await ask.json();
  expect(step.summary).toContain('Doomed');
  expect((await page.request.get(`/api/v1/projects/${id}`, { headers: auth(fullToken) })).status()).toBe(200); // asking changed nothing
  const done = await page.request.delete(`/api/v1/projects/${id}`, {
    headers: { ...auth(fullToken), 'X-Confirmation-Token': step.confirmation_token },
    data: { confirm_name: 'Doomed' },
  });
  expect(done.status()).toBe(204);
  expect((await page.request.get(`/api/v1/projects/${id}`, { headers: auth(fullToken) })).status()).toBe(404);
});

test('revoking a token stops it at once', async () => {
  await page.getByRole('button', { name: 'I have saved it' }).click();
  const row = page.getByRole('list', { name: 'Your tokens' }).getByRole('listitem').filter({ hasText: 'e2e read only' });
  await row.getByRole('button', { name: 'Revoke' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke token' }).click();
  await expect(row).toContainText('Revoked');
  await expect(row.getByRole('button', { name: 'Revoke' })).toHaveCount(0);
  expect((await page.request.get('/api/v1/projects', { headers: auth(readToken) })).status()).toBe(401);
  expect((await page.request.get('/api/v1/projects', { headers: auth(fullToken) })).status()).toBe(200); // the other one still works
  await a11y(page, 'tokens page after a revoke');
});

test('no CSP violations or uncaught errors in the tokens session', () => {
  expect(problems).toEqual([]);
});

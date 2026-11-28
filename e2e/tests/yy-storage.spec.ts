import AxeBuilder from '@axe-core/playwright';
import { execFileSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { BrowserContext, Page, expect, test } from '@playwright/test';

// The Storage page in a real browser: it starts safe (nothing is deleted by itself), it shows real usage, a preview changes
// nothing, and a storage limit that is already exceeded warns at once. The deletion itself (aging files past their lifetime,
// the trash, restoring, removing for good) is proven with real files in the backend integration tests: a browser cannot
// move the clock.
const ADMIN = { email: 'ada@example.com', password: 'correct horse battery' };

test.describe.configure({ mode: 'serial' });

let ctx: BrowserContext;
let page: Page;
const problems: string[] = [];

async function a11y(p: Page, label: string): Promise<void> {
  const r = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  const msg = r.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0]?.target}`).join('\n');
  expect(r.violations, `${label} accessibility violations:\n${msg}`).toEqual([]);
}

test.beforeAll(async ({ browser }) => {
  ctx = await browser.newContext({ viewport: { width: 1300, height: 1100 } });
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

test('with a video stored, the page shows real usage and starts with cleanup off', async ({}, testInfo) => {
  test.setTimeout(120_000);
  mkdirSync(testInfo.outputDir, { recursive: true });
  const mp4 = `${testInfo.outputDir}/store.mp4`;
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=320x180:rate=25:duration=3', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', mp4]);
  await page.getByRole('link', { name: 'Projects' }).click();
  await page.getByLabel('New project name').fill('Storage check');
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByRole('heading', { name: 'Storage check' })).toBeVisible();
  await page.getByRole('checkbox', { name: /I own this content/ }).check();
  await page.locator('#file').setInputFiles(mp4);
  await expect(page.getByRole('listitem').filter({ hasText: 'store' }).getByText('Ready')).toBeVisible({ timeout: 90_000 });

  await page.getByRole('link', { name: 'Storage' }).click();
  await expect(page.getByRole('heading', { name: 'Storage', level: 1 })).toBeVisible();
  await expect(page.getByText('Nothing is removed automatically unless you switch cleanup on')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /Clean up automatically/ })).not.toBeChecked();
  await expect(page.getByRole('table', { name: 'By project (largest first)' })).toContainText('Storage check');
  await expect(page.getByRole('table', { name: 'By kind of file' })).toContainText('original');
  await expect(page.getByLabel('Source videos and what is made from them')).toHaveValue('7'); // the suggested lifetimes are filled in
  await expect(page.getByLabel('Rendered clips and previews')).toHaveValue('30');
  await expect(page.getByText('No cleanup has run yet.')).toBeVisible();
  await a11y(page, 'storage page');
});

test('a preview shows what would happen and removes nothing', async () => {
  await page.getByRole('button', { name: 'Preview what would be removed' }).click();
  await expect(page.getByText('would go to the trash')).toBeVisible();
  await expect(page.getByText('would be skipped because they are in use')).toBeVisible();
  await expect(page.getByRole('button', { name: /Remove now/ })).toHaveCount(0); // nothing due, so no way to remove
  await expect(page.getByText('The trash is empty.')).toBeVisible();
  await a11y(page, 'storage page with a preview');

  await page.getByRole('button', { name: 'Check for stray files' }).click();
  await expect(page.getByText('0 stray files, 0 records with no file.')).toBeVisible();
});

test('rules are validated, and a limit that is already exceeded warns straight away', async () => {
  await page.getByLabel('Thumbnails').fill('0');
  await page.getByRole('button', { name: 'Save rules' }).click();
  await expect(page.getByRole('alert')).toContainText('1 to 3650');
  await page.getByLabel('Thumbnails').fill('30');

  await page.getByLabel(/Storage limit in GB/).fill('0.000001'); // 1000 bytes: far less than is in use
  await page.getByRole('button', { name: 'Save rules' }).click();
  await expect(page.getByText('Rules saved.')).toBeVisible();
  await expect(page.getByText('Storage is over 95% of your limit')).toBeVisible();
  await a11y(page, 'storage page over its limit');

  await page.getByRole('button', { name: /Notifications/ }).click();
  await expect(page.getByRole('region', { name: 'Notifications' })).toContainText(/Storage is \d+% full/);
  await page.getByRole('button', { name: /Notifications/ }).click();

  await page.getByLabel(/Storage limit in GB/).fill('');
  await page.getByRole('button', { name: 'Save rules' }).click();
  await expect(page.getByText('Rules saved.')).toBeVisible();
  await expect(page.getByText('Storage is over 95%')).toHaveCount(0);
});

test('nothing was deleted: the video still plays', async () => {
  await page.getByRole('link', { name: 'Projects' }).click();
  await page.getByRole('link', { name: 'Storage check' }).click();
  await page.getByRole('link', { name: 'store' }).first().click();
  await expect(page.locator('video')).toBeVisible();
  await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 30_000 }).toBeGreaterThanOrEqual(1);
  await expect(page.getByText('files were removed by the storage cleanup')).toHaveCount(0);
});

test('no CSP violations or uncaught errors on the storage pages', () => {
  expect(problems).toEqual([]);
});

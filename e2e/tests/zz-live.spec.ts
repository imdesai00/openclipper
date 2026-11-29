import AxeBuilder from '@axe-core/playwright';
import { BrowserContext, Page, expect, test } from '@playwright/test';
import { ChildProcess, execFileSync, spawn } from 'node:child_process';

// A live session in a real browser against the real stack: ffmpeg stands in for OBS (it pushes RTMP to the real
// MediaMTX), the live worker records it, espeak speech comes back as a live transcript, and a clip is cut while the
// stream is still running. NOT covered: OBS itself, and any real YouTube live stream.
const ADMIN = { email: 'ada@example.com', password: 'correct horse battery' };
const SENTENCE = 'The quick brown fox jumps over the lazy dog near the river bank.';

test.describe.configure({ mode: 'serial' });

let ctx: BrowserContext;
let page: Page;
let pusher: ChildProcess | null = null;
const problems: string[] = [];

function tool(name: string): boolean {
  try {
    execFileSync(name, [name === 'ffmpeg' ? '-version' : '--version'], { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

async function a11y(p: Page, label: string): Promise<void> {
  const r = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  const msg = r.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0]?.target}`).join('\n');
  expect(r.violations, `${label} accessibility violations:\n${msg}`).toEqual([]);
}

test.beforeAll(async ({ browser }) => {
  ctx = await browser.newContext();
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
  pusher?.kill('SIGKILL');
  await ctx.close();
  expect(problems).toEqual([]);
});

test('OBS-style push: key shown once, status goes live, transcript appears, a clip is cut while streaming', async ({}, testInfo) => {
  test.skip(!tool('espeak-ng'), 'SKIPPED: espeak-ng is not installed (it generates the spoken audio)');
  test.skip(!tool('ffmpeg'), 'SKIPPED: ffmpeg is not installed on the machine running the tests (it plays the part of OBS)');
  test.setTimeout(420_000);
  const wav = testInfo.outputPath('speech.wav');
  execFileSync('espeak-ng', ['-s', '140', '-w', wav, `${SENTENCE} ${SENTENCE} Artificial intelligence is changing how people edit video.`]);

  await page.getByRole('link', { name: 'Projects' }).click();
  await page.getByLabel('New project name').fill('Live check');
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByRole('heading', { name: 'Live check' })).toBeVisible();
  await page.getByRole('link', { name: 'Live', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Live', exact: true })).toBeVisible();
  await expect(page.getByTestId('live-off')).toHaveCount(0); // the worker's heartbeat is there

  await page.getByLabel('Title').fill('Friday show');
  await page.getByRole('button', { name: 'Create session' }).click();
  const keyBox = page.getByTestId('stream-key');
  await expect(keyBox).toBeVisible();
  const server = (await keyBox.getByTestId('obs-server').textContent())!.trim();
  const key = (await keyBox.getByTestId('obs-key').textContent())!.trim();
  expect(server).toMatch(/^rtmp:\/\/.+\/live$/);
  expect(key).toMatch(/^[0-9a-f-]{36}\?key=.{20,}/);
  await a11y(page, 'live page with stream key');

  await keyBox.getByRole('link', { name: 'Open the monitor' }).click();
  await expect(page.getByRole('heading', { name: 'Friday show' })).toBeVisible();
  await expect(page.getByTestId('live-status')).toHaveAttribute('data-status', 'waiting');

  // Push to the address the page showed, the way OBS would (localhost is where compose publishes the port).
  const url = `${server.replace(/\/\/[^/]+/, '//127.0.0.1:1935')}/${key}`;
  pusher = spawn('ffmpeg', [
    '-hide_banner', '-loglevel', 'error', '-re',
    '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25',
    '-stream_loop', '-1', '-i', wav,
    '-t', '300', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '50', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-ar', '44100', '-f', 'flv', url,
  ], { stdio: 'ignore' });

  await expect(page.getByTestId('live-status')).toHaveAttribute('data-status', 'live', { timeout: 60_000 });
  await expect(page.getByTestId('live-status')).toContainText('recorded', { timeout: 60_000 });

  // The live transcript: speech recognised from the running stream.
  await expect(page.getByTestId('live-transcript')).toContainText(/quick brown/i, { timeout: 200_000 });
  await a11y(page, 'live monitor while streaming');

  // Cut while the stream is still being pushed.
  await page.getByRole('button', { name: 'Last 30 seconds' }).click();
  const cuts = page.getByTestId('cuts');
  await expect(cuts.getByRole('link')).toHaveCount(1, { timeout: 30_000 });
  expect(pusher.exitCode).toBeNull();
  await cuts.getByRole('link').first().click();
  await expect(page.getByText('Ready', { exact: true }).first()).toBeVisible({ timeout: 180_000 });
  await expect(page.locator('video')).toBeVisible();
  expect(pusher.exitCode, 'the stream must still be running when the clip is ready').toBeNull();
  await a11y(page, 'cut clip source page');

  // End the session from the monitor.
  await page.goBack();
  await page.getByRole('button', { name: 'End session' }).first().click();
  await page.getByRole('dialog').getByRole('button', { name: 'End session' }).click();
  await expect(page.getByTestId('live-status')).toHaveAttribute('data-status', 'ended', { timeout: 30_000 });
});

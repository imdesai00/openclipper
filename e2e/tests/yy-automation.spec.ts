import AxeBuilder from '@axe-core/playwright';
import { execFileSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { BrowserContext, Page, expect, test } from '@playwright/test';

// Automation in a real browser against the real stack: real speech recognition runs through a real rule, started both by
// a button and by the rule itself when a video becomes ready. The model-dependent steps are covered by the backend
// integration tests (a scripted model), not here. Runs after transcription.spec.ts (it needs the speech model that spec
// downloads). SKIPPED (not passed) without espeak-ng.
const ADMIN = { email: 'ada@example.com', password: 'correct horse battery' };
const SPEECH = 'The quick brown fox jumps over the lazy dog near the river.';
const SECRET = 'SECRETTOKEN123';

test.describe.configure({ mode: 'serial' });

let ctx: BrowserContext;
let page: Page;
const problems: string[] = [];
let projectUrl = '';

function has(cmd: string, arg = '--version'): boolean {
  try {
    execFileSync(cmd, [arg], { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

/** Everything these tests generate their media with. ffmpeg only understands a single-dash -version. */
function can(): boolean {
  return has('espeak-ng') && has('ffmpeg', '-version');
}

async function a11y(p: Page, label: string): Promise<void> {
  const r = await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  const msg = r.violations.map((v) => `${v.id} (${v.nodes.length}): ${v.nodes[0]?.target}`).join('\n');
  expect(r.violations, `${label} accessibility violations:\n${msg}`).toEqual([]);
}

function makeVideo(dir: string, name: string): string {
  mkdirSync(dir, { recursive: true });
  const wav = `${dir}/${name}.wav`;
  const mp4 = `${dir}/${name}.mp4`;
  execFileSync('espeak-ng', ['-s', '150', '-w', wav, SPEECH]);
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=0x20242c:s=320x180:r=25', '-i', wav, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', mp4]);
  return mp4;
}

async function upload(file: string, title: string): Promise<void> {
  await page.getByRole('checkbox', { name: /I own this content/ }).check();
  await page.locator('#file').setInputFiles(file);
  const row = page.getByRole('listitem').filter({ hasText: title });
  await expect(row.getByText('Ready')).toBeVisible({ timeout: 90_000 });
}

async function openAutomation(): Promise<void> {
  await page.goto(projectUrl);
  await page.getByRole('link', { name: 'Automation' }).click();
  await expect(page.getByRole('heading', { name: 'Automation', level: 1 })).toBeVisible();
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

test('make a project with a video, then a rule that is checked by the server', async ({}, testInfo) => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed (they generate the test video and speech)');
  test.setTimeout(180_000);
  await page.getByRole('link', { name: 'Projects' }).click();
  await page.getByLabel('New project name').fill('Auto check');
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByRole('heading', { name: 'Auto check' })).toBeVisible();
  projectUrl = page.url();
  await page.getByRole('checkbox', { name: /I own this content/ }).check();
  await upload(makeVideo(testInfo.outputDir, 'first'), 'first');

  await openAutomation();
  await expect(page.getByText('No rules yet.')).toBeVisible();
  await expect(page.getByText('Nothing is published anywhere')).toBeVisible();
  await a11y(page, 'automation page, no rules');

  await page.getByRole('button', { name: 'New rule' }).click();
  await page.getByLabel('Name', { exact: true }).fill('Just transcribe');
  await page.getByRole('radio', { name: /Manually/ }).check();
  // Removing "Find highlights" takes the steps that need it with it, so the form cannot describe an invalid rule.
  await page.getByRole('checkbox', { name: 'Find highlights' }).uncheck();
  for (const label of ['Make clips', 'Write titles and descriptions', 'Render']) {
    await expect(page.getByRole('checkbox', { name: new RegExp(label) })).not.toBeChecked();
  }
  await page.getByLabel('Clips per video (at most)').fill('99');
  await page.getByRole('button', { name: 'Save rule' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'max_clips must be 1 to 20' })).toBeVisible();
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue('Just transcribe'); // nothing typed is lost
  await page.getByLabel('Clips per video (at most)').fill('3');
  await a11y(page, 'automation rule form');
  await page.getByRole('button', { name: 'Save rule' }).click();
  const card = page.getByRole('article', { name: 'Rule Just transcribe' });
  await expect(card).toBeVisible();
  await expect(card).toContainText('Runs when you press Run on a video: transcribe.');
  await expect(card.getByText('Off', { exact: true })).toBeVisible();
});

test('a manual run does real work, and a video already transcribed is not transcribed again', async () => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed');
  test.setTimeout(240_000);
  const card = page.getByRole('article', { name: 'Rule Just transcribe' });
  await card.getByLabel('Video to run Just transcribe on').selectOption({ label: 'first' });
  await card.getByRole('button', { name: 'Run on this video' }).click();
  const runs = card.getByRole('list', { name: 'Runs of Just transcribe' });
  await expect(runs).toContainText('first');
  await expect(runs).toContainText('Finished', { timeout: 200_000 }); // real recognition, advanced by the periodic tick
  await expect(runs).not.toContainText('Failed');
  await a11y(page, 'automation page with a finished run');

  // The words are really there.
  await runs.getByRole('link', { name: 'first' }).click();
  const transcript = page.getByRole('region', { name: 'Transcript' });
  await expect(transcript.getByRole('list', { name: 'Transcript segments' })).toContainText('quick brown', { timeout: 30_000 });

  // A second manual run on the same video is refused: a rule processes a video once.
  await openAutomation();
  const again = page.getByRole('article', { name: 'Rule Just transcribe' });
  await again.getByLabel('Video to run Just transcribe on').selectOption({ label: 'first' });
  await again.getByRole('button', { name: 'Run on this video' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'already processed this video' })).toBeVisible();
});

test('a rule that is on starts by itself when a new video becomes ready', async ({}, testInfo) => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed');
  test.setTimeout(300_000);
  await page.getByRole('button', { name: 'New rule' }).click();
  await page.getByLabel('Name', { exact: true }).fill('Watch');
  await page.getByRole('checkbox', { name: 'Find highlights' }).uncheck();
  await page.getByRole('checkbox', { name: /Switch this rule on/ }).check();
  await page.getByRole('button', { name: 'Save rule' }).click();
  const card = page.getByRole('article', { name: 'Rule Watch' });
  await expect(card.getByText('On', { exact: true })).toBeVisible();
  await expect(card).toContainText('Starts when a video finishes processing: transcribe.');

  await page.goto(projectUrl);
  await upload(makeVideo(testInfo.outputDir, 'second'), 'second');
  await openAutomation();
  const runs = page.getByRole('list', { name: 'Runs of Watch' });
  await expect(runs).toContainText('second', { timeout: 120_000 }); // nobody pressed anything
  await expect(runs).toContainText('source ready');
  await expect(runs).toContainText('Finished', { timeout: 200_000 });
  await expect(runs).not.toContainText('first'); // the video that was there before the rule is left alone
});

test('an admin pauses everything, everyone sees why, and resuming lifts it', async () => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed');
  await page.getByRole('link', { name: 'Settings' }).click();
  const card = page.getByRole('region', { name: 'Automation' });
  await card.getByLabel(/Reason/).fill('checking the brakes');
  await card.getByRole('button', { name: 'Pause all automation' }).click();
  await expect(card.getByText('paused', { exact: false }).first()).toBeVisible();
  await expect(card.getByRole('button', { name: 'Resume automation' })).toBeVisible();
  await a11y(page, 'settings with automation paused');

  await page.reload();
  await expect(page.getByRole('status').filter({ hasText: 'Automation is paused by an admin: checking the brakes' })).toBeVisible();
  await openAutomation();
  await expect(page.getByRole('status').filter({ hasText: 'Automation is paused: checking the brakes' })).toBeVisible();
  const watch = page.getByRole('article', { name: 'Rule Watch' });
  await watch.getByLabel('Video to run Watch on').selectOption({ label: 'second' });
  await watch.getByRole('button', { name: 'Run on this video' }).click();
  await expect(page.getByRole('alert').filter({ hasText: /paused by an admin|already processed/ })).toBeVisible();

  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('region', { name: 'Automation' }).getByRole('button', { name: 'Resume automation' }).click();
  await expect(page.getByRole('region', { name: 'Automation' }).getByRole('button', { name: 'Pause all automation' })).toBeVisible();
  await page.reload();
  await expect(page.getByText('Automation is paused by an admin')).toHaveCount(0);
});

test('spend limits are validated and saved; the webhook address is a secret', async () => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed');
  await page.getByRole('link', { name: 'Settings' }).click();
  const card = page.getByRole('region', { name: 'Automation' });
  await card.getByLabel('Most per day ($)').fill('-5');
  await card.getByRole('button', { name: 'Save limits' }).click();
  await expect(card.getByRole('alert')).toContainText('zero or more');
  await card.getByLabel('Most per day ($)').fill('1.50');
  await card.getByLabel('Most per month ($)').fill('20');
  await card.getByRole('button', { name: 'Save limits' }).click();
  await expect(card.getByText('Limits saved.')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('region', { name: 'Automation' }).getByLabel('Most per day ($)')).toHaveValue('1.50');

  const c2 = page.getByRole('region', { name: 'Automation' });
  await c2.getByLabel('Address').fill('http://127.0.0.1:9/hook');
  await c2.getByRole('button', { name: 'Save webhook' }).click();
  await expect(c2.getByRole('alert')).toContainText(/not allowed|private/i); // an internal address is refused up front
  await c2.getByLabel('Address').fill(`https://8.8.8.8/hook/${SECRET}`);
  await c2.getByRole('button', { name: 'Save webhook' }).click();
  await expect(c2.getByText('Webhook saved.')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('region', { name: 'Automation' })).toContainText('Saved:'); // wait for it to load
  const shown = await page.getByRole('region', { name: 'Automation' }).innerText();
  expect(shown).not.toContain(SECRET); // the secret never comes back
  await a11y(page, 'settings with caps and a webhook');
});

test('a test message reaches the bell, and a webhook that cannot deliver says so', async () => {
  test.skip(!can(), 'SKIPPED: espeak-ng or ffmpeg is not installed');
  test.setTimeout(120_000);
  await page.getByRole('region', { name: 'Automation' }).getByRole('button', { name: 'Send a test' }).click();
  await expect(page.getByText('A test message was sent')).toBeVisible();
  await expect(async () => {
    await page.reload();
    await page.getByRole('button', { name: /Notifications/ }).click();
    await expect(page.getByRole('region', { name: 'Notifications' })).toContainText('OpenClipper test');
    // Whatever the network does (refused, timed out, or a 404 from a stranger's server), delivery is never reported as sent.
    await expect(page.getByRole('region', { name: 'Notifications' })).toContainText('The webhook did not get this');
  }).toPass({ timeout: 90_000, intervals: [3_000] });
  await a11y(page, 'notification panel');
  expect(await page.getByRole('region', { name: 'Notifications' }).innerText()).not.toContain(SECRET);
  await page.getByRole('button', { name: 'Mark all as read' }).click();
  await expect(page.getByTestId('unread')).toHaveCount(0);
});

test('no CSP violations or uncaught errors in the automation session', () => {
  expect(problems).toEqual([]);
});

import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { shot } from './helpers';

// SR-665: the overview page of a busy project (8768) and of an empty one (8769); tests/e2e/server.py.
const open = (page: Page, port = 8768) => page.goto(`http://127.0.0.1:${port}/?page=overview#token=e2e-token`);
const part = (page: Page, title: string) => page.getByRole('region', { name: title });
const TITLES = ['Intents in progress', 'Landings', 'Questions waiting for the owner', 'Open faults',
  'Open known issues', 'Next idea to propose', 'Other ideas', 'Ideas due for cleaning'];

test('EX-2: each part is shown with the next idea and its reason', async ({ page }, info) => {
  await open(page);
  await expect(part(page, 'Intents in progress')).toContainText('plan');
  await expect(part(page, 'Landings')).toContainText('feat-cost');
  await expect(part(page, 'Questions waiting for the owner')).toContainText('Which colour for the totals?');
  await expect(part(page, 'Open faults')).toContainText('the stop hook fails');
  await expect(part(page, 'Next idea to propose')).toContainText('sign the packages');
  await expect(part(page, 'Next idea to propose')).toContainText('two people wait for it');
  await expect(part(page, 'Ideas due for cleaning')).toContainText('60 days');
  await expect(page.getByText(/last read at/)).toBeVisible();
  await expect(page.locator('#study-room button')).toHaveCount(0); // it only shows
  await shot(page, info, 'overview');
  await page.setViewportSize({ width: 390, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, info, 'overview-narrow');
});

test('EX-1: an idea added elsewhere appears within 30 seconds without a reload', async ({ page }) => {
  await open(page);
  await expect(part(page, 'Next idea to propose')).toContainText('sign the packages');
  await page.evaluate(() => { (window as unknown as { same: boolean }).same = true; });
  execFileSync(process.env.IASO_PYTHON ?? 'python', ['-m', 'iaso', 'ideas', 'add', 'keep the totals red',
    '--why', 'asked twice', '--priority', 'now', '--reason', 'it is wrong today', '--root', process.env.IASO_E2E_OVERVIEW!],
  { env: { ...process.env, PYTHONPATH: fileURLToPath(new URL('../../../src', import.meta.url)) } });
  await expect(part(page, 'Next idea to propose')).toContainText('keep the totals red', { timeout: 30000 });
  expect(await page.evaluate(() => (window as unknown as { same?: boolean }).same)).toBe(true);
});

test('EX-3: an unreachable iaso is said, the last content stays, and it recovers', async ({ page }, info) => {
  await open(page);
  await expect(part(page, 'Landings')).toContainText('feat-cost');
  await page.route('**/api/overview', route => route.abort());
  await expect(page.getByRole('alert')).toContainText(/Out of date since .+: iaso cannot be reached/, { timeout: 30000 });
  await expect(part(page, 'Landings')).toContainText('feat-cost');
  await expect(page.getByText(/last read at/)).toHaveCount(0);
  await shot(page, info, 'overview-out-of-date');
  await page.unroute('**/api/overview');
  await expect(page.getByRole('alert')).toHaveCount(0, { timeout: 30000 });
  await expect(page.getByText(/last read at/)).toBeVisible();
});

test('EX-4: an empty project says there is nothing in each part', async ({ page }, info) => {
  await open(page, 8769);
  for (const title of TITLES.filter(t => t !== 'Landings')) await expect(part(page, title)).toContainText('Nothing.');
  await expect(part(page, 'Landings')).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByText('Not read')).toHaveCount(0);
  await shot(page, info, 'overview-empty');
});

test('EX-5: an idea holding a script is shown as text and nothing runs', async ({ page }) => {
  await open(page);
  await expect(part(page, 'Other ideas')).toContainText('<script>window.ran=1</script>');
  await expect(part(page, 'Other ideas')).toContainText('<b>bold</b>');
  await expect(page.locator('#study-room img, #study-room script, #study-room b')).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { ran?: number }).ran)).toBeUndefined();
});

test('the studies page is what opens without the overview address', async ({ page }) => {
  await page.goto('http://127.0.0.1:8768/#token=e2e-token');
  await expect(page.getByRole('navigation', { name: 'Studies' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Overview' })).toHaveCount(0);
});

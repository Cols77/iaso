import { expect, test, type Page } from '@playwright/test';
import { writeFileSync } from 'node:fs';
import { shot } from './helpers';

// SR-715, SR-716: the loop's page on a project with a running loop (8770); tests/e2e/server.py.
const LOOP = 'b'.repeat(12);
const open = (page: Page, more = '') => page.goto(`http://127.0.0.1:8770/?page=loop${more}#token=e2e-token`);
const step = (page: Page, title: string) => page.getByRole('region', { name: title, exact: true });
const check = (page: Page, title: string, says: string) => step(page, title).getByRole('group', { name: says });

test('SR-715: a map changed and saved is the recipe it is opened from next', async ({ page }, info) => {
  await open(page);
  await expect(step(page, 'Clarify')).toBeVisible();
  await expect(check(page, 'Proof', 'a requirement with no proof').getByRole('radio', { name: 'Hint' })).toBeChecked();
  await shot(page, info, 'loop-map');
  await check(page, 'Proof', 'a requirement with no proof').getByText('Stop').click();
  await step(page, 'Plan review').getByLabel('Skip this step').check();
  await expect(page.getByText('2 changes not saved')).toBeVisible();
  await page.getByLabel('Recipe name').fill('careful');
  await page.getByRole('button', { name: 'Save as a recipe' }).click();
  await expect(page.getByText(/Saved as careful/)).toBeVisible();
  await shot(page, info, 'loop-map-saved');
  await open(page);
  await page.getByLabel('Start from').selectOption({ label: 'careful (yours)' });
  await expect(check(page, 'Proof', 'a requirement with no proof').getByRole('radio', { name: 'Stop' })).toBeChecked();
  await expect(step(page, 'Plan review').getByLabel('Skip this step')).toBeChecked();
  await expect(page.getByText(/Skips the plan review/)).toBeVisible();
});

test('SR-716: a check lights up when it happens, and one to come is changed', async ({ page }, info) => {
  await open(page, `&loop=${LOOP}`);
  await expect(page.getByRole('heading', { name: 'add multiply next to add' })).toBeVisible();
  await expect(step(page, 'Clarify')).toContainText('gave a hint at');
  await expect(step(page, 'Build')).not.toContainText('src/calc.py');
  const project = (await (await page.request.get('http://127.0.0.1:8770/api/workspace', { headers: { Authorization: 'Bearer e2e-token' } })).json()).project.root;
  writeFileSync(`${project}/now`, '');
  await expect(step(page, 'Build')).toContainText('the tests of src/calc.py were not run');
  await step(page, 'Build').scrollIntoViewIfNeeded();
  await shot(page, info, 'loop-live');
  await check(page, 'Proof', 'a requirement with no proof').getByText('Off').click();
  await page.getByRole('button', { name: 'Apply to this loop' }).click();
  await expect(page.getByRole('heading', { name: 'Changed while it ran' })).toBeVisible();
  await expect(check(page, 'Proof', 'a requirement with no proof').getByRole('radio', { name: 'Off' })).toBeChecked();
  await shot(page, info, 'loop-changed');
  await page.setViewportSize({ width: 390, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, info, 'loop-narrow');
});

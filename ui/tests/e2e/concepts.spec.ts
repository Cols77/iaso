import { expect, test } from '@playwright/test';
import { shot } from './helpers';

// SR-638: the concepts page, opened with no design in mind, on the real server and bundle.
test('the owner finds a concept by name, follows links and goes back', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.goto('/#token=e2e-token');
  await page.getByRole('button', { name: /^the project's words/ }).click();
  await expect(page.getByRole('list', { name: 'Concepts' }).getByRole('listitem')).toHaveCount(3);
  await shot(page, info, 'concepts-list');
  await page.getByLabel(/Find a concept/).fill('first picture');
  await expect(page.getByRole('list', { name: 'Concepts' }).getByRole('listitem')).toHaveCount(1);
  await page.getByRole('button', { name: 'The sketch' }).click();
  await expect(page.locator('figure.study-diagram svg')).toBeVisible();
  await shot(page, info, 'concept-note');
  await page.locator('a.concept').click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('The loop');
  await page.locator('a.concept').click();
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('The gate');
  await page.getByRole('button', { name: 'Back to The loop' }).click();
  await expect(page.getByRole('list', { name: 'What links here' })).toContainText('The sketch');
  await page.getByRole('button', { name: 'Correct this note' }).click();
  await page.getByLabel(/Meaning/).fill('One idea, taken to proof.');
  await shot(page, info, 'concept-correct');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.locator('.issue-lead')).toHaveText('One idea, taken to proof.');
  expect(errors).toEqual([]);
});

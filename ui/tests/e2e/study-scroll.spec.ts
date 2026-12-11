import { expect, test } from '@playwright/test';

for (const viewport of [{ width: 1440, height: 360 }, { width: 390, height: 360 }]) {
  test(`a directly opened study scrolls to the end at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.goto('/?study=how-iaso-s-background-jobs-run#token=e2e-token');
    const title = page.getByRole('heading', { name: "How iaso's background jobs run" });
    const footer = page.getByText('These correct your understanding only', { exact: false });
    await expect(title).toBeVisible();
    await expect(footer).not.toBeInViewport();
    await page.mouse.move(viewport.width * 0.75, viewport.height - 24);
    await page.mouse.wheel(0, 1200);
    await expect(footer).toBeInViewport();
  });
}

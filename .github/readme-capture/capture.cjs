const { runCapture } = require('./common.cjs');

runCapture(async ({ page, snap, pause, goto }) => {
  const base = 'http://127.0.0.1:8765';
  await goto(base + '/login');
  await page.locator('input[name=password]').fill('readme-preview-local-only');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(base + '/');
  await pause(4500);
  await snap('dashboard');
  await page.locator('a[href="/tasks"]').first().click();
  await page.getByText('Summarize recent changes', { exact: true }).first().waitFor();
  await pause(4600);
  await page.locator('a[href="/schedules"]').first().click();
  await page.getByText('Weekday test review', { exact: true }).first().waitFor();
  await pause(4600);
  await snap('schedules');
  await page.locator('a[href="/history"]').first().click();
  await page.getByText('Review the test suite', { exact: true }).first().waitFor();
  await pause(4700);
  await snap('history');
});

import { expect, test } from '@playwright/test';

// Travel budget, overview and pacing on /travel (NJO-45). Place search and
// weather are answered here, because they need outside services. The user is
// seeded in tools/e2e_server.py.
const day = (offset: number) => {
  const now = new Date();
  now.setDate(now.getDate() + offset);
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
};

test('travel: set the budget, plan a trip, see pacing, savings gap and weather', async ({ page }) => {
  await page.goto('/#startup_secret=e2e-secret');
  await page.locator('input[autocomplete="username"]').fill('e2e_travel_user');
  await page.locator('input[type="password"]').fill('e2e-travel-password-1234');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Home', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Plan', exact: true }).click();
  await page.getByRole('link', { name: 'Travel', exact: true }).click();
  await expect(page.getByText('Set a yearly travel budget')).toBeVisible();

  // 300 EUR of travel, but no trip and no budget yet.
  const allSpent = page.getByText(/^All travel spent · /).locator('..');
  await expect(allSpent).toContainText('€300.00');
  await expect(page.getByText(/^Travel budget · /).locator('..')).toContainText('Not set');
  await expect(page.getByText('No trips yet, so no spending belongs to a trip.')).toBeVisible();
  await page.getByRole('button', { name: 'Create a trip' }).click();
  await expect(page.getByLabel('Trip name')).toBeFocused();

  await page.getByText('Travel budget settings').click();
  await page.getByLabel('Yearly travel budget (EUR)').fill('1000');
  await page.getByRole('button', { name: 'Save travel budget' }).click();
  await expect(page.getByText('Travel budget saved.')).toBeVisible();
  await expect(page.getByText('30% used. €700.00 remains for this period.')).toBeVisible();

  const trips = page.getByRole('table', { name: 'Travel trips' });
  for (const [name, start, end] of [['Now', day(-1), day(2)], ['Overlap', day(0), day(1)], ['Later', day(60), day(66)]]) {
    await page.getByLabel('Trip name').fill(name);
    await page.getByLabel('Start date').fill(start);
    await page.getByLabel('End date').fill(end);
    await page.getByLabel('Envelope (EUR)').fill('400');
    await page.getByLabel('Local currency').selectOption('USD');
    await page.getByRole('button', { name: 'Create trip' }).click();
    await expect(trips.getByRole('row').filter({ hasText: name })).toBeVisible();
  }
  // The seeded 300 EUR hotel is from today: 200 EUR was planned for two days.
  await expect(trips.getByRole('row').filter({ hasText: 'Now' })).toContainText('Faster than plan · Day 2/4');
  // The hotel is inside two trips, and the total counts it once.
  await expect(trips.getByRole('row').filter({ hasText: 'Overlap' })).toContainText('€300.00');
  await expect(page.getByText('All trips: €300.00 spent of €1,200.00 in envelopes')).toBeVisible();
  await expect(page.getByText(/An expense inside two trips counts once here/)).toBeVisible();
  // Another period changes only the total of all travel.
  await page.getByLabel('Travel period').selectOption('Custom');
  // From first: on the first of a month the period starts today, so Through cannot be earlier yet.
  await page.getByLabel('From').fill(day(-1));
  await page.getByLabel('Through').fill(day(-1));
  await expect(allSpent).toContainText('€0.00');
  await expect(page.getByText('All trips: €300.00 spent of €1,200.00 in envelopes')).toBeVisible();
  await page.getByRole('button', { name: 'Details for Now' }).click();
  await expect(page.getByRole('img', { name: /€300.00 spent, €200.00 planned/ })).toBeVisible();

  await page.route('**/travel/places?*', (route) => route.fulfill({
    json: [{ name: 'Lisbon, Portugal', latitude: 38.7, longitude: -9.1 }] }));
  await page.route('**/weather', (route) => route.fulfill({
    json: [{ date: day(60), t_max: 21, t_min: 12, precip_mm: 0 },
      { date: day(61), t_max: 19, t_min: 11, precip_mm: 4 }] }));
  await page.getByRole('button', { name: 'Details for Later' }).click();
  const details = page.getByRole('group', { name: 'Details of Later' });
  await expect(details).toContainText('Local currency USD');
  await expect(details).toContainText('Savings gap €400.00');
  await details.getByLabel('Search a destination for Later').fill('lisbon');
  await details.getByRole('button', { name: 'Look up' }).click();
  await details.getByRole('button', { name: 'Use Lisbon, Portugal' }).click();
  await details.getByRole('button', { name: 'Show the forecast for Lisbon, Portugal' }).click();
  await expect(details).toContainText('on 1 of 2 days');
  await page.reload();
  await expect(trips.getByRole('row').filter({ hasText: 'Later' })).toContainText('Lisbon, Portugal');
});

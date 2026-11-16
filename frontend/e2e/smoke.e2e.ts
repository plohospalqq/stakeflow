import { expect, test, type Page } from '@playwright/test';

/** Everything the page complained about: uncaught errors and console errors. */
function watchForErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  return errors;
}

/**
 * The basemap comes from a third party. The tests must not depend on it, so its style is
 * replaced by an empty one (the app's own layers still draw on it) and nothing else is fetched.
 */
async function stubBasemap(page: Page): Promise<void> {
  await page.route('https://tiles.openfreemap.org/**', (route) => {
    const isStyle = route.request().url().includes('/styles/');
    return isStyle
      ? route.fulfill({ json: { version: 8, name: 'stub', sources: {}, layers: [] } })
      : route.abort();
  });
}

async function scrollsSideways(page: Page): Promise<boolean> {
  return page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
}

/** Every route with its main heading (any heading where the wording is not the point). */
const ROUTES: { path: string; heading?: string }[] = [
  { path: '/' },
  { path: '/companies/aker-bp', heading: 'Aker BP' },
  { path: '/companies/equinor', heading: 'Equinor (NCS only)' },
  { path: '/fields' },
  { path: '/fields/26376286', heading: 'Johan Sverdrup' },
  { path: '/scenarios', heading: 'What could move a share price?' },
  { path: '/track-record', heading: 'Every prediction, scored' },
  { path: '/anomalies', heading: 'Unexpected drops and spikes' },
  { path: '/ask' },
];

for (const { path, heading } of ROUTES) {
  test(`${path} renders, fits the screen and stays quiet`, async ({ page }) => {
    const errors = watchForErrors(page);
    await page.goto(`${path}?lang=en`);
    await expect(page.getByRole('heading', { level: 1, name: heading }).first()).toBeVisible();
    await page.waitForLoadState('networkidle');
    expect(await scrollsSideways(page)).toBe(false);
    expect(errors).toEqual([]);
  });
}

test('an unknown address says so instead of breaking', async ({ page }) => {
  await page.goto('/no-such-page');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.getByRole('main').getByRole('link').first().click();
  await expect(page).toHaveURL(/\/$/);
});

test('charts are drawn, and the scenario path follows the controls', async ({ page }) => {
  await page.goto('/scenarios?lang=en');
  const chart = page.getByRole('img', { name: /AKRBP share price/ });
  await expect(chart).toHaveAttribute('aria-label', /Dashed scenario path, not a forecast/);
  // A real canvas with something on it, not just the accessible summary
  const canvas = chart.locator('canvas');
  await expect(canvas).toBeVisible();
  const painted = await canvas.evaluate((node) => {
    if (!(node instanceof HTMLCanvasElement)) return false;
    const pixels = node.getContext('2d')?.getImageData(0, 0, node.width, node.height).data;
    return pixels ? pixels.some((value) => value !== 0) : false;
  });
  expect(painted).toBe(true);

  const before = await chart.getAttribute('aria-label');
  await page.getByRole('button', { name: 'Stronger dollar' }).click();
  await expect(chart).not.toHaveAttribute('aria-label', before ?? '');
  await expect(chart).toHaveAttribute('aria-label', /by 6 May 2027/);
});

test('the map draws and its circles follow the timeline', async ({ page }) => {
  await stubBasemap(page);
  await page.goto('/map?lang=en');
  await expect(page.locator('.maplibregl-canvas')).toBeVisible();
  const slider = page.getByRole('slider', { name: 'Month on the shelf timeline' });
  const latest = await slider.getAttribute('aria-valuetext');
  await slider.focus();
  await page.keyboard.press('Home');
  await expect(slider).not.toHaveAttribute('aria-valuetext', latest ?? '');
  // The keyboard way in: the list opens a field
  await page
    .getByRole('button', { name: /^Johan Sverdrup/ })
    .first()
    .click();
  await expect(page.getByRole('heading', { name: 'Johan Sverdrup' }).first()).toBeVisible();
  expect(await scrollsSideways(page)).toBe(false);
});

test('another language is fetched when chosen and remembered', async ({ page }) => {
  const errors = watchForErrors(page);
  const chunks: string[] = [];
  page.on('request', (request) => {
    if (/\/assets\/(uk|nb)-.*\.js$/.test(request.url())) chunks.push(request.url());
  });
  await page.goto('/companies/equinor?lang=en');
  await expect(page.getByRole('heading', { level: 1, name: 'Equinor (NCS only)' })).toBeVisible();
  expect(chunks).toEqual([]);

  await page.evaluate(() => window.localStorage.setItem('stakeflow-lang', 'uk'));
  await page.goto('/companies/equinor');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Equinor (лише норвезький шельф)' }),
  ).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'uk');
  expect(chunks).toHaveLength(1);
  expect(chunks[0]).toMatch(/\/uk-/);
  expect(errors).toEqual([]);
});

test('switching language in the page needs no reload', async ({ page, isMobile }) => {
  test.skip(isMobile, 'the switch sits in the settings sheet on phones; covered by unit tests');
  await page.goto('/scenarios?lang=en');
  const language = page.getByRole('group', { name: 'Language' }).first();
  await language.getByRole('button', { name: 'Norsk bokmål' }).click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Hva kan flytte en aksjekurs?' }),
  ).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'nb');
});

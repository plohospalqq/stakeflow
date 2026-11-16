import { defineConfig, devices } from '@playwright/test';

const PORT = 4173;

/**
 * End-to-end smoke tests in a real browser, against the production build in mocks mode: no
 * backend and no network, so they are deterministic and run on every push. They cover what the
 * unit tests cannot see: that every route renders, charts and the map draw, a language chunk
 * loads on demand, nothing scrolls sideways on a phone and nothing lands in the console.
 */
export default defineConfig({
  testDir: './e2e',
  testMatch: '*.e2e.ts',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: `http://localhost:${PORT}`,
    // Reduced motion: every entrance shows its final state at once, so nothing is mid-animation.
    contextOptions: { reducedMotion: 'reduce' },
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'desktop',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    { name: 'phone', use: { ...devices['Pixel 7'], viewport: { width: 390, height: 844 } } },
  ],
  webServer: {
    command: `pnpm build && pnpm preview --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    env: { VITE_USE_MOCKS: 'true', VITE_FEATURE_ASK: 'true' },
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});

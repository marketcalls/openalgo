import { defineConfig, devices } from '@playwright/test'

/**
 * The chart parity check alone (`e2e/viz-parity.spec.ts`), on a Vite server of
 * its own, so it never meets a dev server already running on 5173.
 * PW_CHROME may name a Chromium to launch in place of Playwright's own.
 */
const PORT = 5199

export default defineConfig({
  testDir: './e2e',
  testMatch: 'viz-parity.spec.ts',
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${PORT}`,
    ...devices['Desktop Chrome'],
    launchOptions: process.env.PW_CHROME ? { executablePath: process.env.PW_CHROME } : {},
  },
  webServer: {
    command: `npx vite --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/e2e/viz-parity/index.html`,
    reuseExistingServer: true,
    timeout: 120 * 1000,
  },
})

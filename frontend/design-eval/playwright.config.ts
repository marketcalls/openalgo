import { cpus } from 'node:os'
import { defineConfig } from '@playwright/test'
import { chromiumExecutable } from './browser.ts'

const workers =
  Number(process.env.DESIGN_EVAL_WORKERS) || Math.max(1, Math.min(4, cpus().length - 1))

export default defineConfig({
  testDir: './run',
  testMatch: 'design.spec.ts',
  fullyParallel: true,
  workers,
  retries: 0,
  timeout: 180_000,
  reporter: [['line']],
  outputDir: './reports/playwright',
  globalSetup: './run/setup.ts',
  globalTeardown: './run/teardown.ts',
  use: {
    browserName: 'chromium',
    launchOptions: {
      executablePath: chromiumExecutable(),
      args: ['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
    },
  },
})

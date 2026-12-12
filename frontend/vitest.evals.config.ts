import { defineConfig } from 'vitest/config'
import base from './vitest.config'

/**
 * The math evals: measurements for `python -m evals --area math`, not unit
 * tests, so the default `vitest` run leaves them out.
 */
export default defineConfig({
  ...base,
  test: {
    ...base.test,
    include: ['src/evals/**/*.eval.ts'],
  },
})

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, type TaskMeta } from 'vitest'

/**
 * A number a math eval reports to `python -m evals`, which judges it against
 * `expected` with the tolerance in evals/thresholds/math-frontend.json.
 */
export interface Measurement {
  name: string
  value: number
  unit: string
  expected?: number
}

declare module 'vitest' {
  interface TaskMeta {
    measurements?: Measurement[]
  }
}

const DATA = join(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  '..',
  '..',
  'evals',
  'math',
  'data'
)

/** A table the Python reference wrote to evals/math/data. */
export function mathData<T>(name: string): T {
  return JSON.parse(readFileSync(join(DATA, `${name}.json`), 'utf8')) as T
}

export type Recorder = (name: string, value: number, expected?: number, unit?: string) => void

/** Adds measurements to the running test's report entry; a value that is not finite fails the test instead. */
export function recorder(meta: TaskMeta): Recorder {
  meta.measurements ??= []
  const measurements = meta.measurements
  return (name, value, expected, unit = '') => {
    expect.soft(Number.isFinite(value), `${name}: no finite value`).toBe(true)
    if (!Number.isFinite(value)) return
    measurements.push(
      expected === undefined ? { name, value, unit } : { name, value, unit, expected }
    )
  }
}

/**
 * The versions the server accepts are pinned to the installed openalgo-charts.
 *
 * `test/fixtures/chart_sync/versions.json` lists them; a Python test pins the
 * server's constants to it, and this one pins it to the library this build
 * ships, so a library bump that writes a new chart state or drawings version
 * fails here until the server accepts it, instead of every save of that
 * version being skipped.
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { CHART_STATE_VERSION, VERSION } from 'openalgo-charts'
import { DRAWING_STATE_VERSION, migrateDrawings } from 'openalgo-charts/draw'
import { describe, expect, it } from 'vitest'
import { ACCEPTED_VERSIONS, chartSyncLibrary } from './chartSync'

const HERE = dirname(fileURLToPath(import.meta.url))
const VERSIONS = JSON.parse(
  readFileSync(resolve(HERE, '../../../../test/fixtures/chart_sync/versions.json'), 'utf-8')
) as {
  envelope: number[]
  library: string
  chart_state: number[]
  drawings: number[]
  timeframes: number[]
  scrub: number
}

describe('the accepted versions follow the installed library', () => {
  it('names the installed library', () => {
    expect(VERSIONS.library).toBe(VERSION)
    expect(chartSyncLibrary()).toBe(VERSION)
  })

  it("accepts the library's chart state version, and nothing newer", () => {
    expect(VERSIONS.chart_state).toContain(CHART_STATE_VERSION)
    expect(Math.max(...VERSIONS.chart_state)).toBe(CHART_STATE_VERSION)
  })

  it("accepts the library's drawings version and what its migration writes", () => {
    expect(VERSIONS.drawings).toContain(DRAWING_STATE_VERSION)
    expect(Math.max(...VERSIONS.drawings)).toBe(DRAWING_STATE_VERSION)
    const migrated = migrateDrawings([
      { id: 'old1', tool: 'horizontal-line', paneIndex: 0, points: [{ time: 60, price: 10 }] },
    ])
    expect(VERSIONS.drawings).toContain(migrated.version)
  })

  it('is what the builder checks entries against', () => {
    expect([...ACCEPTED_VERSIONS.envelope]).toEqual(VERSIONS.envelope)
    expect([...ACCEPTED_VERSIONS.chart_state]).toEqual(VERSIONS.chart_state)
    expect([...ACCEPTED_VERSIONS.drawings]).toEqual(VERSIONS.drawings)
    expect([...ACCEPTED_VERSIONS.timeframes]).toEqual(VERSIONS.timeframes)
  })
})

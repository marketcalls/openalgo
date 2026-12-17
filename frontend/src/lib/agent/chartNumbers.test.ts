import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { CHART_NUMBER_PATCHES, indianChartNumbers } from '../../../vite/chartNumbers'

const CHARTS = path.join(
  path.dirname(createRequire(import.meta.url).resolve('@openuidev/react-components')),
  'components',
  'Charts'
)

const MODULES = {
  ticks: path.join(CHARTS, 'utils', 'styleUtils.mjs'),
  tooltip: path.join(CHARTS, 'shared', 'core', 'PortalTooltip', 'utils', 'index.mjs'),
  scatter: path.join(CHARTS, 'ScatterChart', 'utils', 'scatterChartUtils.mjs'),
}

/** The patched module's exported function, run as the browser would. */
function patched(file: string, name: string): (value: unknown) => string {
  const code = indianChartNumbers(readFileSync(file, 'utf-8'), file)
  if (code === null) throw new Error(`${file} was not patched`)
  const body = code.replace(/^export \{[^}]*\};?$/m, '').replace(/^import .*$/gm, '')
  return new Function(`${body}\nreturn ${name};`)() as (value: unknown) => string
}

describe('react-components charts write Indian figures', () => {
  it('patches each installed module it names, and only those', () => {
    for (const file of Object.values(MODULES)) {
      expect(CHART_NUMBER_PATCHES.some((patch) => patch.module.test(file))).toBe(true)
      expect(indianChartNumbers(readFileSync(file, 'utf-8'), file)).not.toBeNull()
    }
    expect(
      indianChartNumbers('const x = 1', path.join(CHARTS, 'PieChart', 'PieChart.mjs'))
    ).toBeNull()
  })

  it.each([
    [0, '0'],
    [85000, '85,000'],
    [12.5, '12.50'],
    [-45000, '-45,000'],
    [123456, '1.2L'],
    [4500000, '45L'],
    [12345678, '1.2Cr'],
    [452000000, '45Cr'],
    [1.2e12, '1,20,000Cr'],
  ])('writes an axis tick of %s as %s, never K or M', (value, text) => {
    expect(patched(MODULES.ticks, 'numberTickFormatter')(value)).toBe(text)
  })

  it.each([
    [1234, '1,234'],
    [98765.4, '98,765.4'],
    [452000000, '45.2Cr'],
    [-3456789, '-34.5L'],
  ])('writes a hover value of %s as %s', (value, text) => {
    expect(patched(MODULES.tooltip, 'tooltipNumberFormatter')(value)).toBe(text)
  })

  it('refuses a module whose number formatting changed', () => {
    const changed = readFileSync(MODULES.ticks, 'utf-8').replace('+ "K"', '+ "k"')
    expect(() => indianChartNumbers(changed, MODULES.ticks)).toThrow(/no longer holds/)
    expect(() => indianChartNumbers('export {}', MODULES.tooltip)).toThrow(/no longer holds/)
  })
})

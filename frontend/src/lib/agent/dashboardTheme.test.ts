import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { RETURN_COLORS } from '@/lib/trading/returnTone'
import { dashboardTheme } from './dashboardTheme'

const STYLES = readFileSync(path.resolve(__dirname, '../../index.css'), 'utf-8')

/** The declarations of one theme block written at the top level of the stylesheet. */
function block(selector: string): Map<string, string> {
  const escaped = selector.replace('.', '\\.')
  const found = new RegExp(`^${escaped} \\{([^}]*)\\}`, 'm').exec(STYLES)
  expect(found, `${selector} block`).not.toBeNull()
  const declarations = new Map<string, string>()
  for (const line of (found?.[1] ?? '').split(';')) {
    const [name, ...value] = line.split(':')
    if (name.trim().startsWith('--')) declarations.set(name.trim(), value.join(':').trim())
  }
  return declarations
}

describe('the dashboard theme', () => {
  it.each([
    ['light', false, RETURN_COLORS.light],
    ['dark', true, RETURN_COLORS.dark],
  ])('draws up and down in the price charts %s pair', (_mode, dark, pair) => {
    const theme = dashboardTheme(dark)

    expect([theme.div9, theme.good, theme.goodMark]).toEqual([pair.up, pair.up, pair.up])
    expect([theme.div1, theme.bad, theme.badMark]).toEqual([pair.down, pair.down, pair.down])
  })

  it.each([
    false,
    true,
  ])('draws its series in tokens of its own, leaving the app palette as it is (dark %s)', (dark) => {
    const theme = dashboardTheme(dark)

    expect([theme.series1, theme.series2, theme.series3, theme.series4, theme.series5]).toEqual([
      'var(--series-1)',
      'var(--series-2)',
      'var(--series-3)',
      'var(--series-4)',
      'var(--series-5)',
    ])
  })

  it('maps its series tokens to utilities like every other token', () => {
    for (const step of [1, 2, 3, 4, 5]) {
      expect(STYLES).toContain(`--color-series-${step}: var(--series-${step});`)
    }
  })

  it.each([
    ':root',
    '.dark',
    '.analyzer',
  ])('names only tokens that are a whole colour in %s', (selector) => {
    const declared = block(selector)
    const named = Object.values(dashboardTheme(selector !== ':root')).filter((value) =>
      value?.includes('var(')
    )

    expect(named.length).toBeGreaterThan(0)
    for (const value of named) {
      const name = /^var\((--[a-z0-9-]+)\)$/.exec(value ?? '')?.[1]
      expect(name, `${value} is a token used as it is`).toBeDefined()
      expect(declared.get(name ?? ''), `${name} in ${selector}`).toMatch(/^oklch\(/)
    }
  })
})

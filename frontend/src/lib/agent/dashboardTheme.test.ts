import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { RETURN_COLORS } from '@/lib/trading/returnTone'
import { dashboardTheme } from './dashboardTheme'
import { INTELLIGENT_CHART } from './viewTokens'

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
  ])("draws its first six series in the Intelligent UI library's chart colours (dark %s)", (dark) => {
    const theme = dashboardTheme(dark)

    expect([
      theme.series1,
      theme.series2,
      theme.series3,
      theme.series4,
      theme.series5,
      theme.series6,
    ]).toEqual([...INTELLIGENT_CHART])
  })

  it.each([
    false,
    true,
  ])('draws eight distinct series, none the grey of Other (dark %s)', (dark) => {
    const theme = dashboardTheme(dark)
    const series = [1, 2, 3, 4, 5, 6, 7, 8].map(
      (step) => theme[`series${step}` as keyof typeof theme]
    )

    expect(new Set(series).size).toBe(8)
    expect(series).not.toContain(theme.mutedMark)
    expect(series.every(Boolean)).toBe(true)
  })

  it.each([
    false,
    true,
  ])('keeps two ink levels and a grid lighter than the border (dark %s)', (dark) => {
    const theme = dashboardTheme(dark)

    expect(theme.inkSecondary).toBe('color-mix(in srgb, var(--foreground) 64%, transparent)')
    expect(theme.inkMuted).toBe('color-mix(in srgb, var(--foreground) 52%, transparent)')
    expect(theme.grid).not.toBe(theme.border)
    expect(theme.grid).toContain('var(--border)')
  })

  it.each([
    false,
    true,
  ])('maps the whole diverging ramp, down through grey to up (dark %s)', (dark) => {
    const theme = dashboardTheme(dark)
    const { up, down } = dark ? RETURN_COLORS.dark : RETURN_COLORS.light
    const ramp = [1, 2, 3, 4, 5, 6, 7, 8, 9].map(
      (step) => theme[`div${step}` as keyof typeof theme]
    )

    expect(ramp.every(Boolean)).toBe(true)
    expect(new Set(ramp).size).toBe(9)
    expect([ramp[0], ramp[4], ramp[8]]).toEqual([down, 'var(--muted)', up])
    for (const step of ramp.slice(1, 4)) expect(step).toContain(down)
    for (const step of ramp.slice(5, 8)) expect(step).toContain(up)
  })

  it.each([
    ':root',
    '.dark',
    '.analyzer',
  ])('names only tokens that are a whole colour in %s, alone or mixed', (selector) => {
    const declared = block(selector)
    const named = Object.values(dashboardTheme(selector !== ':root')).flatMap((value) =>
      [...(value ?? '').matchAll(/var\([^)]*\)/g)].map((match) => match[0])
    )

    expect(named.length).toBeGreaterThan(0)
    for (const value of named) {
      const name = /^var\((--[a-z0-9-]+)\)$/.exec(value ?? '')?.[1]
      expect(name, `${value} is a token used as it is`).toBeDefined()
      expect(declared.get(name ?? ''), `${name} in ${selector}`).toMatch(/^oklch\(/)
    }
  })
})

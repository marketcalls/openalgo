/**
 * The dashboard library's theme for a data view: OpenAlgo's surfaces and text,
 * and the Intelligent UI library's chart colours, so a data view and a view's
 * Chart in one answer draw their series alike.
 *
 * Every token named here is one complete colour in each theme, so it can be
 * used alone or mixed with `color-mix`, never split into channels.
 */

import type { ThemeProviderProps } from '@openuidev/dashboard-library'
import { INTELLIGENT_CHART } from '@/lib/agent/viewTokens'
import { returnColors } from '@/lib/trading/returnTone'

type DashboardTheme = NonNullable<ThemeProviderProps['lightTheme']>

const token = (name: string) => `var(--${name})`
const mix = (colour: string, percent: number, other = 'transparent') =>
  `color-mix(in srgb, ${colour} ${percent}%, ${other})`
const MUTED = token('muted-foreground')
const MIDPOINT = token('muted')
const INK = token('foreground')

/**
 * The dashboard library's own series 7 and 8 (a sienna and a cyan), which the
 * Intelligent UI library's six chart colours have no match for.
 */
const LIBRARY_SERIES = {
  light: ['#a0522d', '#00cbd9'],
  dark: ['#b8693a', '#00cbd9'],
} as const

/** Nine steps from one pole through the grey midpoint to the other, the poles whole. */
function diverging(low: string, high: string) {
  const toward = (pole: string, percent: number) => mix(pole, percent, MIDPOINT)
  return {
    div1: low,
    div2: toward(low, 75),
    div3: toward(low, 50),
    div4: toward(low, 25),
    div5: MIDPOINT,
    div6: toward(high, 25),
    div7: toward(high, 50),
    div8: toward(high, 75),
    div9: high,
  }
}

/**
 * The library's tokens that carry meaning, mapped onto ours; the rest keep its defaults.
 *
 * Up and down are the price charts' own pair, so a gain reads in the same green
 * here as on every candle and in the market cards beside it, and a diverging
 * bar runs from down through grey to up.
 */
export function dashboardTheme(dark: boolean): DashboardTheme {
  const { up, down } = returnColors(dark)
  const [series7, series8] = LIBRARY_SERIES[dark ? 'dark' : 'light']
  return {
    page: token('card'),
    surface: token('card'),
    border: token('border'),
    grid: mix(token('border'), 50),
    ink: INK,
    inkSecondary: mix(INK, 64),
    inkMuted: mix(INK, 52),
    series1: INTELLIGENT_CHART[0],
    series2: INTELLIGENT_CHART[1],
    series3: INTELLIGENT_CHART[2],
    series4: INTELLIGENT_CHART[3],
    series5: INTELLIGENT_CHART[4],
    series6: INTELLIGENT_CHART[5],
    series7,
    series8,
    mutedMark: MUTED,
    ...diverging(down, up),
    good: up,
    goodMark: up,
    bad: down,
    badMark: down,
  }
}

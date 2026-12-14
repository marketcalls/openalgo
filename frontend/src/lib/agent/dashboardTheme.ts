/**
 * The dashboard library's theme for a data view, written in OpenAlgo's tokens.
 *
 * Every token named here is one complete colour in each theme, so it is used
 * as it is, never wrapped in another colour function.
 */

import type { ThemeProviderProps } from '@openuidev/dashboard-library'
import { returnColors } from '@/lib/trading/returnTone'

type DashboardTheme = NonNullable<ThemeProviderProps['lightTheme']>

const token = (name: string) => `var(--${name})`
const MUTED = token('muted-foreground')

/**
 * The library's tokens that carry meaning, mapped onto ours; the rest keep its defaults.
 *
 * Up and down are the price charts' own pair, so a gain reads in the same green
 * here as on every candle and in the market cards beside it.
 */
export function dashboardTheme(dark: boolean): DashboardTheme {
  const { up, down } = returnColors(dark)
  return {
    page: token('card'),
    surface: token('card'),
    border: token('border'),
    grid: token('border'),
    ink: token('foreground'),
    inkSecondary: MUTED,
    inkMuted: MUTED,
    series1: token('series-1'),
    series2: token('series-2'),
    series3: token('series-3'),
    series4: token('series-4'),
    series5: token('series-5'),
    series6: MUTED,
    series7: MUTED,
    series8: MUTED,
    mutedMark: MUTED,
    div1: down,
    div5: MUTED,
    div9: up,
    good: up,
    goodMark: up,
    bad: down,
    badMark: down,
  }
}

/**
 * The dashboard library's theme for a data view: OpenAlgo's surfaces and text,
 * and the Intelligent UI library's chart colours, so a data view and a view's
 * Chart in one answer draw their series alike.
 *
 * Every token named here is one complete colour in each theme, so it is used
 * as it is, never wrapped in another colour function.
 */

import type { ThemeProviderProps } from '@openuidev/dashboard-library'
import { INTELLIGENT_CHART } from '@/lib/agent/viewTokens'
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
    series1: INTELLIGENT_CHART[0],
    series2: INTELLIGENT_CHART[1],
    series3: INTELLIGENT_CHART[2],
    series4: INTELLIGENT_CHART[3],
    series5: INTELLIGENT_CHART[4],
    series6: INTELLIGENT_CHART[5],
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

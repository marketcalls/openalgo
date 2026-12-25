/**
 * The dashboard library's theme for a data view: OpenAlgo's surfaces and text.
 *
 * Every mark (series, Other, the sequential and diverging ramps, good and bad)
 * keeps the library's own palette in light and dark, so a data view draws its
 * marks exactly as OpenUI does.
 *
 * Every token named here is one complete colour in each theme, so it can be
 * used alone or mixed with `color-mix`, never split into channels.
 */

import type { ThemeProviderProps } from '@openuidev/dashboard-library'

const token = (name: string) => `var(--${name})`
const mix = (colour: string, percent: number) =>
  `color-mix(in srgb, ${colour} ${percent}%, transparent)`
const INK = token('foreground')

export type DashboardTheme = NonNullable<ThemeProviderProps['lightTheme']>

/**
 * A chart's own series colours over the library's, in each theme, so a page
 * of several charts gives each colour one meaning.
 */
export interface ChartMarks {
  light: DashboardTheme
  dark: DashboardTheme
}

/** The library's surface and text tokens, mapped onto ours, the same in light and dark. */
export const DASHBOARD_THEME: DashboardTheme = {
  page: token('card'),
  surface: token('card'),
  border: token('border'),
  grid: mix(token('border'), 50),
  ink: INK,
  inkSecondary: mix(INK, 64),
  inkMuted: mix(INK, 52),
}

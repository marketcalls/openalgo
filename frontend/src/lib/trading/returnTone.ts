/**
 * Up or down against a reference price, and the colours a price drawing takes
 * for each.
 *
 * One rule for every price line, area and sparkline the agent draws: a last
 * price at or above the reference is up, and green; below it is down, and red.
 * The reference is the previous session's close on an intraday chart, the
 * first bar's close on a daily or longer one, and, for a sparkline given none,
 * its own first value.
 */

import type { SeriesStyle } from 'openalgo-charts'

export type ReturnTone = 'up' | 'down'

/** Up when `last` is at or above `reference`, down when below. */
export function returnTone(last: number, reference: number): ReturnTone {
  return last < reference ? 'down' : 'up'
}

/**
 * The up and down pair for each ground: the candles' colours, and the chart
 * theme's buy and sell.
 *
 * Tuned rather than taken from the engine's defaults, which are one pair for
 * every host. On a near-black or navy ground both colours sit at the same
 * lightness, so neither direction shouts over the other, and both clear 6:1
 * against the background. On white they are a step darker, because the
 * last-price tag prints white text on them and has to stay readable (4.6:1
 * and 4.9:1). The analyzer shares the dark pair: the mode is told by its
 * violet chrome, and an up candle must mean the same thing in both.
 */
export const RETURN_COLORS = {
  dark: { up: '#14b887', down: '#f0525f' },
  light: { up: '#00855d', down: '#d42f34' },
} as const

export interface ReturnColors {
  up: string
  down: string
}

/** The pair for the page as drawn: `dark` in dark mode and in the analyzer. */
export function returnColors(dark: boolean): ReturnColors {
  return dark ? RETURN_COLORS.dark : RETURN_COLORS.light
}

/** A `#rrggbb` colour at `alpha`. */
export function fade(hex: string, alpha: number): string {
  const value = Number.parseInt(hex.slice(1), 16)
  return `rgba(${(value >> 16) & 255},${(value >> 8) & 255},${value & 255},${alpha})`
}

/** Series drawn as one line, whose colour says which way the price went. */
const LINES = new Set(['line', 'line-markers', 'step'])

/**
 * The style that colours a price series by its return.
 *
 * @param series - The engine's series type, e.g. `area`.
 * @param tone - Which way the last price went against the reference.
 * @param reference - The reference price; a baseline splits its colours there.
 * @param dark - Whether the page is drawn dark.
 * @returns The colours for a line, an area (the same colour fading to nothing
 *   at the floor) or a baseline (up above the reference, down below), or null
 *   for a series coloured bar by bar, such as candles.
 */
export function returnStyle(
  series: string,
  tone: ReturnTone,
  reference: number,
  dark: boolean
): Partial<SeriesStyle> | null {
  const pair = returnColors(dark)
  const color = pair[tone]
  if (LINES.has(series)) return { color }
  if (series === 'area') {
    return { color, areaTopColor: fade(color, dark ? 0.3 : 0.22), areaBottomColor: fade(color, 0) }
  }
  if (series === 'baseline') {
    const fill = dark ? 0.18 : 0.14
    return {
      baseValue: reference,
      topColor: pair.up,
      bottomColor: pair.down,
      areaTopColor: fade(pair.up, fill),
      areaBottomColor: fade(pair.down, fill),
    }
  }
  return null
}

/**
 * The last-price tag and line in the tone, for a series `returnStyle` colours.
 *
 * openalgo-charts 2.7.5 colours the tag by the last bar's own move, so on a down day
 * that ends on an up bar it would print green beside a red line.
 *
 * @returns The chart theme's two tag colours, both in the tone, or null for a
 *   series coloured bar by bar.
 */
export function returnTag(
  series: string,
  tone: ReturnTone,
  dark: boolean
): { lastPriceUp: string; lastPriceDown: string } | null {
  if (!LINES.has(series) && series !== 'area' && series !== 'baseline') return null
  const color = returnColors(dark)[tone]
  return { lastPriceUp: color, lastPriceDown: color }
}

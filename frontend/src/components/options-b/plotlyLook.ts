/**
 * The Plotly figures on the options tools, drawn in the app's own tokens.
 *
 * Every colour is a theme token read through `resolveCssColor`, the bridge the
 * canvas charts use, so a figure follows Live light, Live dark and Analyzer
 * the way the rest of the page does. Figures are set in Geist Mono and words in
 * Mona Sans at the engine size of 11, and the Analyzer grid is dotted, one of
 * the cues that say orders go to the Sandbox.
 *
 * Colour carries meaning only: calls in profit and puts in loss, as on the
 * Option Chain; the sign of an exposure (not money) in info and warning; the
 * current strike in the accent; everything else in ink.
 */
import type * as PlotlyTypes from 'plotly.js'
import { resolveCssColor } from '@/lib/trading/chartTheme'
import { formatIndian } from '@/lib/trading/format'
import type { AppMode, ThemeMode } from '@/stores/themeStore'

export const SANS = "'Mona Sans', ui-sans-serif, system-ui, sans-serif"
export const MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, monospace"

const token = (name: string) => resolveCssColor(`var(${name})`)

/** `color` (an rgb or rgba string) at `alpha`; anything unreadable is kept as it is. */
export function withAlpha(color: string, alpha: number): string {
  const match = color.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/)
  if (!match) return color
  return `rgba(${match[1]},${match[2]},${match[3]},${alpha})`
}

/**
 * The token colours for one look. `mode` and `appMode` are taken so a caller
 * memoises on them: the tokens are read from the document, whose theme class
 * the store has already switched by the time the page renders.
 */
export function plotlyLook(_mode: ThemeMode, appMode: AppMode) {
  return {
    text: token('--text-2'),
    tick: token('--text-3'),
    ink: token('--foreground'),
    grid: token('--grid'),
    line: token('--line-strong'),
    overlay: token('--overlay'),
    profit: token('--profit'),
    loss: token('--loss'),
    info: token('--info'),
    warning: token('--warning'),
    accent: token('--brand'),
    griddash: (appMode === 'analyzer' ? 'dot' : 'solid') as PlotlyTypes.Dash,
  }
}

export type PlotlyLook = ReturnType<typeof plotlyLook>

/** The hover label on the overlay ground, as the app's popovers are. */
export function hoverLabel(look: PlotlyLook): Partial<PlotlyTypes.HoverLabel> {
  return {
    bgcolor: look.overlay,
    bordercolor: look.line,
    font: { color: look.ink, size: 12, family: MONO },
  }
}

/** One axis: its title in text 2, its ticks in mono text 3, the grid in the grid token. */
export function axisLook(look: PlotlyLook, title?: string): Partial<PlotlyTypes.LayoutAxis> {
  return {
    ...(title
      ? { title: { text: title, font: { color: look.text, size: 12, family: SANS } } }
      : {}),
    tickfont: { color: look.tick, size: 11, family: MONO },
    gridcolor: look.grid,
    griddash: look.griddash,
    linecolor: look.line,
    zerolinecolor: look.line,
    automargin: true,
  }
}

/** The layout every figure starts from: no ground of its own, words in the sans face. */
export function baseLayout(look: PlotlyLook): Partial<PlotlyTypes.Layout> {
  return {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { color: look.text, family: SANS, size: 11 },
    hoverlabel: hoverLabel(look),
    modebar: { bgcolor: 'rgba(0,0,0,0)', color: look.tick, activecolor: look.ink },
  }
}

/** A bar series' fill: the soft tone with its strong outline, so walls read as weight, not alarm. */
export function softBar(color: string, alpha = 0.35): Partial<PlotlyTypes.PlotMarker> {
  return { color: withAlpha(color, alpha), line: { color, width: 1 } }
}

const LAKH = 1e5
const CRORE = 1e7

/**
 * Ticks for a count axis (open interest, its change) in lakh and crore, the way
 * Indian exchanges say them: -10L, -5L, 0, 5L, 10L. Plotly's own big-number
 * ticks are SI (500k, 1M) and it has no lakh format, so the ticks are worked
 * out from the values drawn: about `count` steps of 1, 2 or 5 times a power of
 * ten, zero included, each label carrying the decimals its step needs. Below a lakh
 * a tick is the whole number with Indian grouping.
 */
export function lakhCroreTicks(
  values: readonly number[],
  count = 4
): Partial<PlotlyTypes.LayoutAxis> {
  let low = 0
  let high = 0
  for (const v of values) {
    if (!Number.isFinite(v)) continue
    if (v < low) low = v
    if (v > high) high = v
  }
  const span = high - low
  if (span <= 0) return {}
  // d3's tick step: a power of ten, doubled, made five or ten times when that
  // lands nearer the asked-for count.
  const rough = span / count
  const power = 10 ** Math.floor(Math.log10(rough))
  const error = rough / power
  const step =
    (error >= Math.sqrt(50) ? 10 : error >= Math.sqrt(10) ? 5 : error >= Math.sqrt(2) ? 2 : 1) *
    power
  const largest = Math.max(-low, high)
  const unit = largest >= CRORE ? CRORE : largest >= LAKH ? LAKH : 1
  const suffix = unit === CRORE ? 'Cr' : unit === LAKH ? 'L' : ''
  const decimals = Math.min(2, Math.max(0, Math.ceil(-Math.log10(step / unit))))
  const tickvals: number[] = []
  const ticktext: string[] = []
  for (let i = Math.ceil(low / step); i <= Math.floor(high / step); i++) {
    const v = i * step
    tickvals.push(v)
    ticktext.push(v === 0 ? '0' : `${formatIndian(v / unit, decimals)}${suffix}`)
  }
  return { tickmode: 'array', tickvals, ticktext }
}

/**
 * A figure's title set as a panel header would be: at the top left, in the
 * sans face at 13, semibold. The words stay the page's own.
 */
export const TITLE = {
  x: 0,
  xref: 'container' as const,
  xanchor: 'left' as const,
  pad: { l: 12 },
  font: { family: SANS, size: 13, weight: 600 },
}

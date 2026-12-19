/**
 * The look of every Plotly figure in the app, read from the theme tokens, so a
 * figure sits in whichever look is on (Live light, Live dark, Analyzer) rather
 * than beside it, and sibling figures on the option tools draw alike.
 *
 * Plotly cannot read a CSS variable or oklch, so every token is resolved to an
 * rgb() string with `resolveCssColor`, the reader the canvas charts use. The
 * theme store switches the classes on <html> before it re-renders, so a look
 * built in a memo keyed on the mode reads the tokens of the look just chosen.
 *
 * Words are set in Mona Sans and figures in Geist Mono, at the 12 the type
 * scale starts at, with tick figures at 11; the Analyzer grid is dotted, one of
 * the cues that say orders go to the Sandbox. Colour carries meaning only:
 * calls in profit and puts in loss, as on the Option Chain; the sign of an
 * exposure (not money) in info and warning; the current strike in the accent;
 * the rest in ink and the text tones.
 */
import type * as PlotlyTypes from 'plotly.js'
import type * as React from 'react'
import { isLightTheme, resolveCssColor } from '@/lib/trading/chartTheme'
import { formatIndian } from '@/lib/trading/format'
import type { AppMode, ThemeMode } from '@/stores/themeStore'

/** The app's two faces, as index.css names them in --font-sans and --font-mono. */
export const PLOT_SANS = "'Mona Sans', ui-sans-serif, system-ui, sans-serif"
export const PLOT_MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, monospace"

export interface PlotLook {
  /** The text colour: titles, the ATM and spot marks, an emphasised bar. */
  ink: string
  /** Axis titles, legend and annotation words. */
  text: string
  /** Tick labels and the mode bar. */
  tick: string
  grid: string
  griddash: PlotlyTypes.Dash
  /** Axis and zero lines: the stronger divider, so a zero reads above the grid. */
  line: string
  profit: string
  loss: string
  /** The sign of an exposure, which is not money. */
  info: string
  warning: string
  /** The current strike. */
  accent: string
  /** The hover label's ground: it holds rows of figures, as a popover does. */
  overlay: string
  /** A neutral bar, quieter than ink. */
  quiet: string
  /** A soft fill of the text colour, for a shaded band. */
  band: string
  /** A fill under a curve. */
  quietFill: string
}

const read = (cssColor: string): string => resolveCssColor(cssColor)
const token = (name: string): string => read(`var(${name})`)
const mix = (name: string, percent: number): string =>
  read(`color-mix(in oklab, var(${name}) ${percent}%, transparent)`)

/** `color` (an rgb or rgba string) at `alpha`; anything unreadable is kept as it is. */
export function withAlpha(color: string, alpha: number): string {
  const match = color.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/)
  if (!match) return color
  return `rgba(${match[1]},${match[2]},${match[3]},${alpha})`
}

/** The token colours for one look. */
export function plotLook(mode: ThemeMode, appMode: AppMode): PlotLook {
  const light = isLightTheme(mode, appMode)
  return {
    ink: token('--foreground'),
    text: token('--text-2'),
    tick: token('--text-3'),
    grid: token('--grid'),
    griddash: appMode === 'analyzer' ? 'dot' : 'solid',
    line: token('--line-strong'),
    profit: token('--profit'),
    loss: token('--loss'),
    info: token('--info'),
    warning: token('--warning'),
    accent: token('--brand'),
    overlay: token('--overlay'),
    quiet: mix('--text-3', light ? 55 : 70),
    band: mix('--foreground', light ? 6 : 8),
    quietFill: mix('--text-3', 16),
  }
}

/** One axis: its title in sans text 2, its ticks in mono text 3, the grid in the grid token. */
export function plotAxis(look: PlotLook, title?: string): Partial<PlotlyTypes.LayoutAxis> {
  return {
    ...(title
      ? { title: { text: title, font: { family: PLOT_SANS, color: look.text, size: 12 } } }
      : {}),
    tickfont: { family: PLOT_MONO, color: look.tick, size: 11 },
    gridcolor: look.grid,
    griddash: look.griddash,
    linecolor: look.line,
    zerolinecolor: look.line,
    automargin: true,
  }
}

/**
 * The hover label on the overlay ground with the stronger divider round it, as
 * the app's popovers are: Plotly draws no shadow, and in Live light the overlay
 * is the panel's own white. On that ground a curve drawn in ink keeps a visible
 * swatch in a unified label. Words are ink, figures in mono at 12.
 */
export function plotHoverLabel(look: PlotLook): Partial<PlotlyTypes.HoverLabel> {
  return {
    bgcolor: look.overlay,
    bordercolor: look.line,
    font: { family: PLOT_MONO, color: look.ink, size: 12 },
  }
}

/** Plotly's mode bar on no ground, its glyphs in text 3 and ink when on. */
export function plotModeBar(look: PlotLook): Partial<PlotlyTypes.ModeBar> {
  return { bgcolor: 'rgba(0,0,0,0)', color: look.tick, activecolor: look.ink }
}

/** The parts of a layout every figure shares: no ground of its own, fonts, hover label and mode bar. */
export function plotFrame(look: PlotLook): Partial<PlotlyTypes.Layout> {
  return {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: PLOT_SANS, color: look.text, size: 12 },
    hoverlabel: plotHoverLabel(look),
    modebar: plotModeBar(look),
  }
}

// Lucide's outline glyphs (24 grid, 2 stroke, as every icon in the app) for
// the buttons the figures keep in Plotly's mode bar, 2D and 3D.
const glyph = (inner: string): string =>
  `url("data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>${inner}</svg>`
  )}")`

/**
 * Set as the style of the element around a Plot, with PLOT_MODEBAR as its
 * class: each glyph as a mask image the mode bar's buttons are drawn through.
 */
export const PLOT_MODEBAR_GLYPHS = {
  '--plot-glyph-download': glyph(
    '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>'
  ),
  '--plot-glyph-zoom': glyph('<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>'),
  '--plot-glyph-zoom-in': glyph('<path d="M5 12h14"/><path d="M12 5v14"/>'),
  '--plot-glyph-zoom-out': glyph('<path d="M5 12h14"/>'),
  '--plot-glyph-reset': glyph(
    '<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
  ),
  '--plot-glyph-pan': glyph(
    '<path d="M12 2v20"/><path d="m15 19-3 3-3-3"/><path d="m19 9 3 3-3 3"/><path d="M2 12h20"/><path d="m5 9-3 3 3 3"/><path d="m9 5 3-3 3 3"/>'
  ),
  '--plot-glyph-orbit': glyph(
    '<path d="M20.341 6.484A10 10 0 0 1 10.266 21.85"/><path d="M3.659 17.516A10 10 0 0 1 13.74 2.152"/><circle cx="12" cy="12" r="3"/><circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/>'
  ),
  '--plot-glyph-turntable': glyph(
    '<path d="M16.466 7.5C15.643 4.237 13.952 2 12 2 9.239 2 7 6.477 7 12s2.239 10 5 10c.342 0 .677-.069 1-.2"/><path d="m15.194 13.707 3.814 1.86-1.86 3.814"/><path d="M19 15.57c-1.804.885-4.274 1.43-7 1.43-5.523 0-10-2.239-10-5s4.477-5 10-5c4.838 0 8.873 1.718 9.8 4"/>'
  ),
  '--plot-glyph-camera': glyph(
    '<path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/>'
  ),
} as React.CSSProperties

/**
 * Plotly's mode bar drawn in outline glyphs. Plotly keeps its own buttons,
 * titles and clicks; only the picture changes. Its filled path is hidden and
 * the svg box is painted text-3 (ink on hover and when on) through the glyph
 * mask its button names: toImage has no data-attr; zoom is dragmode=zoom in 2D
 * and in a 3D scene; zoom in, zoom out and reset axes are zoom=in, out and
 * reset; a 3D scene adds pan, orbit and turntable dragmodes and its two camera
 * resets, resetDefault (home) and resetLastSave (Plotly's camera picture).
 */
export const PLOT_MODEBAR =
  '[&_.modebar-btn_path]:hidden [&_.modebar-btn_svg]:bg-text-3 [&_.modebar-btn_svg]:mask-contain [&_.modebar-btn_svg]:mask-center [&_.modebar-btn_svg]:mask-no-repeat [&_.modebar-btn.active_svg]:bg-foreground [&_.modebar-btn:hover_svg]:bg-foreground [&_.modebar-btn:not([data-attr])_svg]:mask-(--plot-glyph-download) [&_.modebar-btn[data-val=zoom]_svg]:mask-(--plot-glyph-zoom) [&_.modebar-btn[data-val=in]_svg]:mask-(--plot-glyph-zoom-in) [&_.modebar-btn[data-val=out]_svg]:mask-(--plot-glyph-zoom-out) [&_.modebar-btn[data-val=reset]_svg]:mask-(--plot-glyph-reset) [&_.modebar-btn[data-val=pan]_svg]:mask-(--plot-glyph-pan) [&_.modebar-btn[data-val=orbit]_svg]:mask-(--plot-glyph-orbit) [&_.modebar-btn[data-val=turntable]_svg]:mask-(--plot-glyph-turntable) [&_.modebar-btn[data-attr=resetDefault]_svg]:mask-(--plot-glyph-reset) [&_.modebar-btn[data-attr=resetLastSave]_svg]:mask-(--plot-glyph-camera)'

/**
 * The figure's own title set where a panel header puts its words: top left at
 * the desktop inset of 16, 14 semibold.
 */
export function plotHeaderTitle(
  look: PlotLook,
  text: string
): Partial<PlotlyTypes.Layout['title']> {
  return {
    text,
    font: { family: PLOT_SANS, color: look.ink, size: 14, weight: 600 },
    x: 0,
    xref: 'container',
    xanchor: 'left',
    y: 1,
    yref: 'container',
    yanchor: 'top',
    pad: { l: 16, t: 12, r: 0, b: 0 },
  }
}

/** A legend as a row of words under the plot. */
export function plotLegendBelow(look: PlotLook): Partial<PlotlyTypes.Legend> {
  return {
    orientation: 'h',
    x: 0.5,
    xanchor: 'center',
    y: 0,
    yref: 'container',
    yanchor: 'bottom',
    font: { family: PLOT_SANS, color: look.text, size: 12 },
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

/**
 * The look of the Plotly charts on the options tools, read from the app's
 * theme tokens through the chart theme's own colour reader, so a chart sits in
 * whichever look is on (Live light, Live dark, Analyzer) rather than beside it.
 *
 * Plotly cannot read a CSS variable or oklch, so every token is resolved to an
 * rgb() string with `resolveCssColor`, the reader `buildChartTheme` uses. The
 * theme store switches the classes on <html> before it re-renders, so a look
 * built in a memo keyed on the mode reads the tokens of the look just chosen.
 *
 * Calls are the profit tone and puts the loss tone on every tool; the grid is
 * the grid token, dotted in Analyzer as on the trading charts.
 */
import type * as PlotlyTypes from 'plotly.js'
import type * as React from 'react'
import { isLightTheme, resolveCssColor } from '@/lib/trading/chartTheme'
import type { AppMode, ThemeMode } from '@/stores/themeStore'

export const PLOT_SANS = "'Mona Sans', ui-sans-serif, system-ui, sans-serif"
export const PLOT_MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, monospace"

export interface ToolPlotLook {
  /** The text colour: titles, the ATM and spot marks, an emphasised bar. */
  ink: string
  /** Axis titles, legend and annotation words. */
  text: string
  /** Tick labels and the mode bar. */
  tick: string
  grid: string
  griddash: PlotlyTypes.Dash
  /** Axis lines. */
  line: string
  profit: string
  loss: string
  /** The hover label's ground and words: the ink ground of a tooltip. */
  tooltip: string
  onTooltip: string
  /** A neutral bar, quieter than ink. */
  quiet: string
  /** A soft fill of the text colour, for a shaded band. */
  band: string
  /** Fills under a curve. */
  inkFill: string
  quietFill: string
}

const read = (cssColor: string): string => resolveCssColor(cssColor)
const mix = (token: string, percent: number): string =>
  read(`color-mix(in oklab, var(${token}) ${percent}%, transparent)`)

export function toolPlotLook(mode: ThemeMode, appMode: AppMode): ToolPlotLook {
  const light = isLightTheme(mode, appMode)
  return {
    ink: read('var(--foreground)'),
    text: read('var(--text-2)'),
    tick: read('var(--text-3)'),
    grid: read('var(--grid)'),
    griddash: appMode === 'analyzer' ? 'dot' : 'solid',
    line: read('var(--line)'),
    profit: read('var(--profit)'),
    loss: read('var(--loss)'),
    tooltip: read('var(--ink)'),
    onTooltip: read('var(--on-ink)'),
    quiet: mix('--text-3', light ? 55 : 70),
    band: mix('--foreground', light ? 6 : 8),
    inkFill: mix('--foreground', 8),
    quietFill: mix('--text-3', 16),
  }
}

/** An axis in the tool look: mono ticks in text-3, the title in sans text-2. */
export function plotAxis(look: ToolPlotLook, title?: string): Partial<PlotlyTypes.LayoutAxis> {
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

/** The parts of a layout every tool chart shares: grounds, fonts, hover label and mode bar. */
export function plotFrame(look: ToolPlotLook): Partial<PlotlyTypes.Layout> {
  return {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: PLOT_SANS, color: look.text, size: 12 },
    hoverlabel: {
      bgcolor: look.tooltip,
      bordercolor: look.tooltip,
      font: { family: PLOT_SANS, color: look.onTooltip, size: 12 },
    },
    modebar: { bgcolor: 'rgba(0,0,0,0)', color: look.tick, activecolor: look.ink },
  }
}

// Lucide's outline glyphs (24 grid, 2 stroke, as every icon in the app) for
// the five buttons the tools keep in Plotly's mode bar.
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
} as React.CSSProperties

/**
 * Plotly's mode bar drawn in outline glyphs. Plotly keeps its own buttons,
 * titles and clicks; only the picture changes. Its filled path is hidden and
 * the svg box is painted text-3 (ink on hover and when on) through the glyph
 * mask its button names: toImage has no data-attr, zoom2d is dragmode=zoom,
 * and zoom in, zoom out and reset axes are zoom=in, out and reset.
 */
export const PLOT_MODEBAR =
  '[&_.modebar-btn_path]:hidden [&_.modebar-btn_svg]:bg-text-3 [&_.modebar-btn_svg]:mask-contain [&_.modebar-btn_svg]:mask-center [&_.modebar-btn_svg]:mask-no-repeat [&_.modebar-btn.active_svg]:bg-foreground [&_.modebar-btn:hover_svg]:bg-foreground [&_.modebar-btn:not([data-attr])_svg]:mask-(--plot-glyph-download) [&_.modebar-btn[data-val=zoom]_svg]:mask-(--plot-glyph-zoom) [&_.modebar-btn[data-val=in]_svg]:mask-(--plot-glyph-zoom-in) [&_.modebar-btn[data-val=out]_svg]:mask-(--plot-glyph-zoom-out) [&_.modebar-btn[data-val=reset]_svg]:mask-(--plot-glyph-reset)'

/**
 * The chart's own title set where a panel header puts its words: top left,
 * 14 semibold. The 40 band it sits in is drawn by the panel around the plot.
 */
export function plotHeaderTitle(
  look: ToolPlotLook,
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
export function plotLegendBelow(look: ToolPlotLook): Partial<PlotlyTypes.Legend> {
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

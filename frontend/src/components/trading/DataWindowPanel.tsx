/**
 * The data window: the bar's open, high, low, close and volume at the
 * crosshair, and every study's values on the same bar, for the focused pane.
 *
 * The readings are the library's (`mountDataWindow`). It follows the
 * crosshair by writing text into the rows it built, batched to one update per
 * microtask, so sweeping the crosshair costs no React render at all. React
 * only decides which chart the panel reads, and that changes when focus moves
 * or the pane builds a new chart, not when the pointer moves.
 *
 * A side panel, so it takes width only while it is open; closed, the plot is
 * as wide as it ever was.
 */
import type { Chart } from 'openalgo-charts'
import {
  applyTokens,
  type DataWindowHandle,
  injectWidgetStyles,
  mountDataWindow,
  WIDGET_COMPONENT_CSS,
  type WidgetContext,
  widgetTokens,
} from 'openalgo-charts/widget'
import { useEffect, useRef } from 'react'
import { buildChartTheme, isLightTheme } from '@/lib/trading/chartTheme'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { PANEL_HEADER, PanelShell } from './panelShell'
import { HELP, RULE, SUBTITLE, TITLE } from './panels/panelStyles'

/**
 * The engine draws the readings in its own markup and keeps its own sizes;
 * these put that markup in the terminal's type. Figures and the instrument are
 * data, so they are mono, and the labels stay in the sans in the secondary
 * text colour, so the eye runs down the numbers. Only properties the engine's
 * stylesheet leaves unset are given here: its rules are unlayered and would win.
 *
 * The underscores in the engine's class names are escaped: unescaped, the
 * class compiler reads each one in an arbitrary variant as a space, and the
 * selector would look for an element named `value` that is never there.
 */
const READINGS = cn(
  'oac-widget min-h-0 flex-1',
  String.raw`[&_.oac-data-window\_\_instrument]:font-mono`,
  String.raw`[&_.oac-data-window\_\_time]:font-mono`,
  String.raw`[&_.oac-data-window\_\_label]:text-text-2`,
  String.raw`[&_.oac-data-window\_\_value]:font-mono [&_.oac-data-window\_\_value]:text-foreground`
)

interface Props {
  /** The focused pane's chart, or null while it has none. */
  chart: Chart | null
  paneLabel: string
}

/**
 * Mount the readings into `host` for `chart`. The data window reads the
 * chart, the document and the locale from its context and nothing else.
 */
export function mountChartDataWindow(chart: Chart, host: HTMLElement): DataWindowHandle {
  const doc = host.ownerDocument
  injectWidgetStyles(doc, WIDGET_COMPONENT_CSS)
  const context = { chart, document: doc, locale: 'en-IN' } as unknown as WidgetContext
  return mountDataWindow(context, host)
}

export function DataWindowPanel({ chart, paneLabel }: Props) {
  const rootRef = useRef<HTMLDivElement>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const { mode, appMode } = useThemeStore()

  useEffect(() => {
    const host = hostRef.current
    if (!chart || !host || chart.isDestroyed) return
    const handle = mountChartDataWindow(chart, host)
    return () => handle.destroy()
  }, [chart])

  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const light = isLightTheme(mode, appMode)
    root.dataset.theme = light ? 'light' : 'dark'
    applyTokens(root, widgetTokens(buildChartTheme(mode, appMode), light ? 'light' : 'dark'))
    // The words in the app's sans rather than the engine's system stack, as the
    // terminal's dialogs have them. Set after the tokens, which would replace it.
    root.style.setProperty('--oac-font', 'var(--font-sans)')
  }, [mode, appMode])

  return (
    <PanelShell
      id="oa-panel-data"
      label="Data window"
      storageKey="oa-trading-data-width"
      defaultWidth={280}
    >
      <div className={cn(PANEL_HEADER, RULE, 'items-center gap-2 px-3')}>
        <h2 className={TITLE}>Data window</h2>
        <span className={SUBTITLE}>{paneLabel}</span>
      </div>
      {chart ? null : (
        <p className={cn(HELP, 'px-3 py-4')}>Load a chart in this pane to read its values here.</p>
      )}
      {/* The library's own root class carries its tokens and styles; the
          inline style undoes the full-widget grid it implies. */}
      <div
        ref={rootRef}
        className={READINGS}
        style={{ display: 'block', height: 'auto', overflowY: 'auto', background: 'transparent' }}
      >
        <div ref={hostRef} data-data-window />
      </div>
    </PanelShell>
  )
}

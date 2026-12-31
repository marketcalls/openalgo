import { useEffect, useInsertionEffect, useRef } from 'react'
import type { BottomBarPane, TradingBottomBar } from '@/lib/trading/bottomBar'
import { applyChartDialogMetrics, buildChartTheme, isLightTheme } from '@/lib/trading/chartTheme'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

/**
 * The library's strip height (`BOTTOMBAR_HEIGHT`). The page keeps this much
 * clear under the grid from the first render, before the bar's code arrives.
 */
export const BOTTOM_BAR_PX = 28

export interface BottomBarControl {
  paneLoaded(pane: BottomBarPane): void
}

/**
 * One bottom bar for the whole grid, acting on the focused pane.
 *
 * The bar fills the strip the page keeps clear once the widget tier has
 * loaded, so the chart neither waits for it nor jumps when it arrives. Its
 * root spans the grid column, so Go to and the timezone menu open over the
 * charts rather than clipped inside 28px; only the strip and those popovers
 * take the pointer.
 */
export function ChartBottomBar({
  pane,
  panes,
  focusKey,
  control,
}: {
  /** The focused pane, read at every use. */
  pane(): BottomBarPane | null
  /** Every pane that is up, for putting saved ranges back once the bar loads. */
  panes(): BottomBarPane[]
  /** Changes when focus moves, so the bar re-reads at once rather than on its next tick. */
  focusKey: string
  control: React.MutableRefObject<BottomBarControl | null>
}) {
  const rootRef = useRef<HTMLDivElement>(null)
  const barRef = useRef<TradingBottomBar | null>(null)
  const paneRef = useRef(pane)
  const panesRef = useRef(panes)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    paneRef.current = pane
    panesRef.current = panes
  })
  const { mode, appMode } = useThemeStore()

  useEffect(() => {
    let alive = true
    const root = rootRef.current
    if (!root) return
    import('@/lib/trading/bottomBar')
      .then(({ mountTradingBottomBar }) => {
        if (!alive) return
        const bar = mountTradingBottomBar(root, {
          pane: () => paneRef.current(),
          notify: (text, kind) => (kind === 'error' ? showToast.error(text) : showToast.info(text)),
        })
        const { mode: m, appMode: a } = useThemeStore.getState()
        bar.setTheme(buildChartTheme(m, a), isLightTheme(m, a) ? 'light' : 'dark')
        applyChartDialogMetrics(root)
        barRef.current = bar
        control.current = { paneLoaded: (p) => bar.paneLoaded(p) }
        for (const p of panesRef.current()) bar.paneLoaded(p)
      })
      .catch(() => {
        // Without the bar the charts work exactly as before; the strip stays empty.
      })
    return () => {
      alive = false
      control.current = null
      barRef.current?.destroy()
      barRef.current = null
    }
  }, [control])

  // biome-ignore lint/correctness/useExhaustiveDependencies: focusKey is the trigger
  useEffect(() => {
    barRef.current?.refresh()
  }, [focusKey])

  useEffect(() => {
    const bar = barRef.current
    const root = rootRef.current
    if (!bar || !root) return
    // After the app has switched its tokens, as the panes do.
    const frame = requestAnimationFrame(() => {
      bar.setTheme(buildChartTheme(mode, appMode), isLightTheme(mode, appMode) ? 'light' : 'dark')
      applyChartDialogMetrics(root)
    })
    return () => cancelAnimationFrame(frame)
  }, [mode, appMode])

  return (
    <div
      ref={rootRef}
      // The engine draws the bar; these only say which of the app's tokens it
      // wears. It sits on the band's ground (canvas) like the toolbar and the
      // rails, its top rule turns dashed in Analyzer, and its figures (the
      // ranges and the clock) are in the mono, as every figure on the terminal
      // is. The tokens are set on the bar itself, under the root the engine
      // writes its own set on, so the menus it opens from here keep the
      // engine's overlay ground.
      className={cn(
        'pointer-events-none absolute inset-0',
        '[&>.oac-bottombar]:[--oac-panel:var(--canvas)] [&>.oac-bottombar]:[--oac-tx:var(--foreground)] [&>.oac-bottombar]:[--oac-faint:var(--text-3)]',
        '[&>.oac-bottombar]:[border-top-style:var(--rule-style)]!',
        // Raw, so the class keeps the escaped underscores of the engine's
        // names: a bare underscore in a variant reads as a space.
        String.raw`[&_.oac-bottombar\_\_range]:font-mono! [&_.oac-bottombar\_\_clock]:font-mono!`,
        // Touch: the controls keep their drawn 22, and on a tablet and a
        // phone each takes an invisible layer 37 and 45 high, measured from
        // inside the control's 1px border, so it is at least the 36 and 44 a
        // finger needs even where the strip sits on a half pixel. The widget
        // root ends at the strip's bottom edge and clips there, so the layer
        // reaches up over the chart's time axis rather than down into the
        // dock. The strip stops clipping upwards (it still clips sideways),
        // and the ranges row, which clips its own overflow, takes the same
        // padding with a margin that cancels it, so the layer stays inside
        // the box it clips to and the row stays put.
        'max-xl:[&>.oac-bottombar]:[overflow-x:clip]! max-xl:[&>.oac-bottombar]:[overflow-y:visible]!',
        "max-xl:[&_.oac-bottombar_button]:relative max-xl:[&_.oac-bottombar_button]:before:absolute max-xl:[&_.oac-bottombar_button]:before:inset-x-0 max-xl:[&_.oac-bottombar_button]:before:-top-[14px] max-xl:[&_.oac-bottombar_button]:before:-bottom-[3px] max-xl:[&_.oac-bottombar_button]:before:content-[''] max-md:[&_.oac-bottombar_button]:before:-top-[22px]",
        String.raw`max-xl:[&_.oac-bottombar\_\_ranges]:-mt-[14px] max-xl:[&_.oac-bottombar\_\_ranges]:pt-[14px] max-xl:[&_.oac-bottombar\_\_ranges]:-mb-[3px] max-xl:[&_.oac-bottombar\_\_ranges]:pb-[3px] max-md:[&_.oac-bottombar\_\_ranges]:-mt-[22px] max-md:[&_.oac-bottombar\_\_ranges]:pt-[22px]`
      )}
      data-trading-bottombar
    />
  )
}

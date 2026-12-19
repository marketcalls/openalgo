import { ClipboardList, type LucideIcon, TrendingUp } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { DockTab } from '@/components/trading/dock/dockState'
import type { PanelId } from '@/components/trading/RightRail'
import { TerminalGlyph } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { PhoneMoreSheet } from './PhoneMoreSheet'
import { TAB, TAB_BAR, TAB_IDLE, TAB_ON } from './phoneStyles'
import { type PhoneView, phoneView, viewState } from './phoneViews'

const TABS: readonly { view: PhoneView; label: string; icon: string | LucideIcon }[] = [
  { view: 'chart', label: 'Chart', icon: 'chart-candlestick' },
  { view: 'watchlist', label: 'Watchlist', icon: 'watchlist' },
  // The engine draws no glyph for a book, so these two are the app's.
  { view: 'orders', label: 'Orders', icon: ClipboardList },
  { view: 'positions', label: 'Positions', icon: TrendingUp },
  { view: 'more', label: 'More', icon: 'more' },
]

interface Props {
  panel: PanelId | null
  dock: DockTab | null
  onPanelChange(panel: PanelId | null): void
  onDockChange(dock: DockTab | null): void
}

/**
 * The phone's tab bar, under the work area: the chart, the watchlist, the
 * two books a trader watches most, and More for the rest. It writes the
 * page's own panel and dock state, which are what the desk's right rail and
 * dock tabs write, so it adds no view of its own to remember.
 */
export function PhoneTabBar({ panel, dock, onPanelChange, onDockChange }: Props) {
  const [moreOpen, setMoreOpen] = useState(false)
  const current = moreOpen ? 'more' : phoneView(panel, dock)

  /**
   * Where focus goes when a panel or a book closes. On a desk the right rail
   * and the dock's strip take it back, but a phone hides both, so focus would
   * fall to <body> and the next Tab restart at the top of the page. It lands
   * on the tab now showing instead, and only when it was lost with what
   * closed, as on the desk.
   */
  const tabRefs = useRef<Partial<Record<PhoneView, HTMLButtonElement | null>>>({})
  const previous = useRef({ panel, dock })
  useEffect(() => {
    const was = previous.current
    previous.current = { panel, dock }
    const closed = (was.panel !== null && panel === null) || (was.dock !== null && dock === null)
    if (!closed || document.activeElement !== document.body) return
    tabRefs.current[phoneView(panel, dock)]?.focus()
  }, [panel, dock])

  const select = (view: Exclude<PhoneView, 'more'>) => {
    const next = viewState(view)
    if (next.panel !== undefined) onPanelChange(next.panel)
    onDockChange(next.dock)
  }

  return (
    <nav aria-label="Terminal views" className={TAB_BAR}>
      <div className="flex h-14 items-stretch px-1">
        {TABS.map(({ view, label, icon }) => {
          const tab = (
            <button
              key={view}
              ref={(node) => {
                tabRefs.current[view] = node
              }}
              type="button"
              // More is the sheet's trigger, which opens it and owns its
              // expanded state; the other four write the view at once.
              onClick={view === 'more' ? undefined : () => select(view)}
              aria-current={view === current ? 'true' : undefined}
              className={cn(TAB, view === current ? TAB_ON : TAB_IDLE)}
            >
              <TerminalGlyph icon={icon} size={20} />
              <span className="text-xs leading-4 font-medium whitespace-nowrap">{label}</span>
            </button>
          )
          if (view !== 'more') return tab
          return (
            <PhoneMoreSheet
              key={view}
              open={moreOpen}
              onOpenChange={setMoreOpen}
              panel={panel}
              dock={dock}
              onPanel={(id) => {
                onDockChange(null)
                onPanelChange(id)
              }}
              onDock={onDockChange}
            >
              {tab}
            </PhoneMoreSheet>
          )
        })}
      </div>
    </nav>
  )
}

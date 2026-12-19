/**
 * Which view a phone shows, read from the page's own panel and dock state.
 *
 * A phone has room for one view at a time: the chart, a side panel over it,
 * or a book over both. The tab bar names those views, but it keeps none of
 * its own: every tab writes the panel or the dock tab the desk already
 * remembers, so a trader who turns the phone, or opens the same workspace on
 * a desk, finds the same panel and the same book open.
 */
import type { DockTab } from '@/components/trading/dock/dockState'
import type { PanelId } from '@/components/trading/RightRail'

/**
 * Below 768, the width the phone frame takes over at: written as the exact
 * complement of Tailwind's `md`, so the tab bar this query draws and the
 * right rail and dock strip that `max-md` hides change at the same pixel,
 * at any zoom, and in browsers without range queries.
 */
export const PHONE_QUERY = 'not all and (min-width: 48rem)'

/** The tab bar's five tabs. More stands for every panel and book the four do not name. */
export type PhoneView = 'chart' | 'watchlist' | 'orders' | 'positions' | 'more'

/**
 * The tab that is showing. The dock is drawn over a panel and a panel over
 * the chart, so the dock is read first: what the trader sees is what is lit.
 */
export function phoneView(panel: PanelId | null, dock: DockTab | null): PhoneView {
  if (dock === 'orders' || dock === 'positions') return dock
  if (dock !== null) return 'more'
  if (panel === 'watchlist') return 'watchlist'
  if (panel !== null) return 'more'
  return 'chart'
}

/** What a tab writes. More opens a sheet and writes nothing until a row in it is picked. */
export function viewState(view: Exclude<PhoneView, 'more'>): {
  panel?: PanelId | null
  dock: DockTab | null
} {
  switch (view) {
    case 'chart':
      return { panel: null, dock: null }
    case 'watchlist':
      return { panel: 'watchlist', dock: null }
    // A book leaves the panel as it was, so closing the book returns to it.
    case 'orders':
    case 'positions':
      return { dock: view }
  }
}

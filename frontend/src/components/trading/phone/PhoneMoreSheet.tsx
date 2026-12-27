import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { DOCK_TABS, type DockTab } from '@/components/trading/dock/dockState'
import { type PanelId, RAIL_PANELS } from '@/components/trading/railPanels'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'
import { TerminalGlyph } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { SHEET_GROUP, SHEET_HEADER, SHEET_ROW, SHEET_ROW_IDLE, SHEET_ROW_ON } from './phoneStyles'

interface Entry {
  label: string
  icon: string | LucideIcon
}

/**
 * Every side panel but the watchlist, which has a tab of its own, read from
 * the right rail's own list: its order, names and glyphs, so a panel added to
 * the rail opens on a phone too, and a renamed one reads the same on both.
 */
const PANELS = RAIL_PANELS.filter((entry) => entry.id !== 'watchlist')

/** The books the tab bar has no tab for, named as the dock names them, in the engine's glyphs. */
const BOOK_ICONS = {
  trades: 'swap',
  gtt: 'clock',
} satisfies Record<Exclude<DockTab, 'orders' | 'positions'>, Entry['icon']>

const BOOKS = DOCK_TABS.filter(
  (tab): tab is Extract<(typeof DOCK_TABS)[number], { id: keyof typeof BOOK_ICONS }> =>
    tab.id in BOOK_ICONS
)

interface Props {
  /** The tab that opens the sheet. Focus returns to it when the sheet closes. */
  children: ReactNode
  open: boolean
  onOpenChange(open: boolean): void
  panel: PanelId | null
  dock: DockTab | null
  onPanel(panel: PanelId): void
  onDock(dock: DockTab): void
}

/**
 * The phone's More sheet: the panels and books the tab bar has no room for,
 * so everything the right rail and the dock's tabs open on a desk opens on a
 * phone too. Picking a row opens it and puts the sheet away.
 */
export function PhoneMoreSheet({
  children,
  open,
  onOpenChange,
  panel,
  dock,
  onPanel,
  onDock,
}: Props) {
  const row = (key: string, entry: Entry, current: boolean, pick: () => void) => (
    <li key={key} className="relative min-w-0">
      {current && (
        <span aria-hidden="true" className="absolute inset-y-0 left-0 z-10 w-0.5 bg-brand" />
      )}
      <button
        type="button"
        aria-current={current ? 'true' : undefined}
        onClick={() => {
          pick()
          onOpenChange(false)
        }}
        className={cn(SHEET_ROW, current ? SHEET_ROW_ON : SHEET_ROW_IDLE)}
      >
        <TerminalGlyph icon={entry.icon} size={20} />
        <span className="min-w-0 truncate">{entry.label}</span>
      </button>
    </li>
  )

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetTrigger asChild>{children}</SheetTrigger>
      <SheetContent
        side="bottom"
        className="max-h-[85dvh] gap-0 overflow-y-auto overscroll-contain bg-surface p-0 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
      >
        <SheetHeader className={SHEET_HEADER}>
          <SheetTitle>More</SheetTitle>
          <SheetDescription className="sr-only">
            Open a panel or a book the tab bar has no room for
          </SheetDescription>
        </SheetHeader>
        <p aria-hidden="true" className={SHEET_GROUP}>
          Panels
        </p>
        <ul aria-label="Panels" className="grid grid-cols-2 gap-1 px-1">
          {PANELS.map((entry) =>
            row(entry.id, entry, dock === null && panel === entry.id, () => onPanel(entry.id))
          )}
        </ul>
        <p aria-hidden="true" className={SHEET_GROUP}>
          Books
        </p>
        <ul aria-label="Books" className="grid grid-cols-2 gap-1 px-1">
          {BOOKS.map((tab) =>
            row(tab.id, { label: tab.label, icon: BOOK_ICONS[tab.id] }, dock === tab.id, () =>
              onDock(tab.id)
            )
          )}
        </ul>
      </SheetContent>
    </Sheet>
  )
}

import { Bot, FileCode2, FlaskConical, type LucideIcon, Shapes, Table2 } from 'lucide-react'
import type { ReactNode } from 'react'
import { DOCK_TABS, type DockTab } from '@/components/trading/dock/dockState'
import type { PanelId } from '@/components/trading/RightRail'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'
import { cn } from '@/lib/utils'
import { PhoneGlyph } from './PhoneGlyph'
import { SHEET_GROUP, SHEET_HEADER, SHEET_ROW, SHEET_ROW_IDLE, SHEET_ROW_ON } from './phoneStyles'

interface Entry {
  label: string
  icon: string | LucideIcon
}

/**
 * Every side panel but the watchlist, which has a tab of its own, in the
 * right rail's order and with its names and glyphs. A record rather than a
 * list, so a panel added to the rail fails the type check here until the
 * phone can open it too.
 */
const PANELS = {
  options: { label: 'Option chain', icon: Table2 },
  objects: { label: 'Objects', icon: Shapes },
  alerts: { label: 'Alerts', icon: 'bell' },
  data: { label: 'Data window', icon: 'crosshair' },
  scripts: { label: 'Scripts', icon: FileCode2 },
  backtest: { label: 'Backtest', icon: FlaskConical },
  strategies: { label: 'Strategies', icon: 'trading' },
  agent: { label: 'Agent', icon: Bot },
} satisfies Record<Exclude<PanelId, 'watchlist'>, Entry>

const PANEL_ORDER = Object.keys(PANELS) as (keyof typeof PANELS)[]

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
        <PhoneGlyph icon={entry.icon} size={20} />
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
          {PANEL_ORDER.map((id) =>
            row(id, PANELS[id], dock === null && panel === id, () => onPanel(id))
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

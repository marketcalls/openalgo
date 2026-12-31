/**
 * The indicator browser.
 *
 * It replaces a 264px dropdown that listed all 88 built-ins in one scrolling
 * column. At that length a dropdown is a scroll race: the category headings
 * were there, but you could not jump to one, and nothing remembered what you
 * reach for every day.
 *
 * The left rail is the filter. Every entry is backed by data this app actually
 * has: the four categories the engine tags its descriptors with, what is on
 * this chart right now, what you have starred, and what you added recently.
 * There is deliberately no author column, no popularity score, and no community
 * or store section -- this is a local registry of built-ins, nobody publishes
 * to it, and a column of blanks or a section that opens onto nothing would be
 * furniture pretending to be a feature.
 *
 * Favourites and recents are keyed globally rather than per pane: "my
 * indicators" is a property of the person, not of the pane they happen to have
 * clicked. Both degrade to empty if storage is unavailable rather than throwing
 * on the way into a dialog.
 */
import { useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { fileForScriptId } from '@/lib/trading/openscriptFiles'
import { cn } from '@/lib/utils'
import { CloseButton } from './dialogs/DialogParts'
import { MICRO, PANEL, RULE, SCRIM, TOUCH } from './dialogs/dialogLook'

export interface CatalogEntry {
  id: string
  name: string
  category: string
}

interface Props {
  open: boolean
  /** Every registered indicator. Empty while the tier is still loading. */
  catalog: CatalogEntry[]
  /** What is on this chart right now, in the order the chart holds them. */
  active: { id: string; name: string }[]
  onAdd(indicatorId: string): void
  onRemove(instanceId: string): void
  onSettings(instanceId: string): void
  onClose(): void
}

const FAV_KEY = 'oa-trading-fav-indicators'
const RECENT_KEY = 'oa-trading-recent-indicators'
const RECENT_MAX = 8

function readIds(key: string): string[] {
  try {
    const raw = localStorage.getItem(key)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

function writeIds(key: string, ids: string[]): void {
  try {
    localStorage.setItem(key, JSON.stringify(ids))
  } catch {
    /* private window, quota, storage disabled: the dialog still works */
  }
}

/** Record `id` as most recently used. Exported so the pane can call it too. */
export function noteRecentIndicator(id: string): void {
  const next = [id, ...readIds(RECENT_KEY).filter((x) => x !== id)].slice(0, RECENT_MAX)
  writeIds(RECENT_KEY, next)
}

type SectionId = 'active' | 'favourites' | 'recent' | 'all' | string

export function IndicatorPickerDialog({
  open,
  catalog,
  active,
  onAdd,
  onRemove,
  onSettings,
  onClose,
}: Props) {
  const [section, setSection] = useState<SectionId>('all')
  const [query, setQuery] = useState('')
  const [favourites, setFavourites] = useState<string[]>([])
  const [recent, setRecent] = useState<string[]>([])
  const searchRef = useRef<HTMLInputElement>(null)

  // Read storage on open, not on mount: another pane may have starred something
  // since this dialog was last closed. Done while rendering, as the dialog
  // opens, so it never paints the previous opening's query or stars for a
  // frame; only the focus, which needs the element, waits for the effect.
  const [shownOpen, setShownOpen] = useState(false)
  if (open !== shownOpen) {
    setShownOpen(open)
    if (open) {
      setFavourites(readIds(FAV_KEY))
      setRecent(readIds(RECENT_KEY))
      setQuery('')
    }
  }
  useEffect(() => {
    if (open) searchRef.current?.focus()
  }, [open])

  // Escape calls the newest `onClose` without the listener being added again
  // each time a parent passes a new one.
  const close = useEffectEvent(onClose)
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  /**
   * The studies this trader wrote, told apart from the shipped library.
   *
   * Asked of `fileForScriptId`, which is the inverse of the id the scripts
   * panel registers them under, rather than matched on the category label. A
   * label is a display string and somebody will reword it; the id is the thing
   * that has to keep working, and it is already the pair that opens the source
   * from the legend.
   */
  const mine = useMemo(() => catalog.filter((d) => fileForScriptId(d.id) !== null), [catalog])
  const mineIds = useMemo(() => new Set(mine.map((d) => d.id)), [mine])

  /**
   * Categories the shipped library uses, in descending size.
   *
   * The trader's own studies are excluded: they have a section of their own
   * above, and a study listed in both places is one a reader has to check
   * twice to know they have seen everything once.
   */
  const categories = useMemo(() => {
    const counts = new Map<string, number>()
    for (const d of catalog) {
      if (mineIds.has(d.id)) continue
      counts.set(d.category, (counts.get(d.category) ?? 0) + 1)
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  }, [catalog, mineIds])

  const byId = useMemo(() => new Map(catalog.map((d) => [d.id, d])), [catalog])
  const favSet = useMemo(() => new Set(favourites), [favourites])

  /**
   * The rows for the chosen section, always alphabetical -- except Recent,
   * whose whole point is its order.
   */
  const rows = useMemo(() => {
    const alpha = (list: CatalogEntry[]) => [...list].sort((a, b) => a.name.localeCompare(b.name))
    if (section === 'favourites')
      return alpha(favourites.map((id) => byId.get(id)).filter((d): d is CatalogEntry => !!d))
    if (section === 'recent')
      return recent.map((id) => byId.get(id)).filter((d): d is CatalogEntry => !!d)
    if (section === 'mine') return alpha(mine)
    if (section === 'all') return alpha(catalog)
    // Excluding the trader's own for the same reason the rail does: a library
    // category is what shipped, and theirs is listed above it.
    return alpha(catalog.filter((d) => d.category === section && !mineIds.has(d.id)))
  }, [section, catalog, favourites, recent, byId, mine, mineIds])

  const filter = query.trim().toLowerCase()
  const shown = useMemo(
    () =>
      filter
        ? rows.filter((d) => d.name.toLowerCase().includes(filter) || d.id.includes(filter))
        : rows,
    [rows, filter]
  )

  if (!open) return null

  const toggleFavourite = (id: string) => {
    const next = favSet.has(id) ? favourites.filter((x) => x !== id) : [...favourites, id]
    setFavourites(next)
    writeIds(FAV_KEY, next)
  }

  const add = (id: string) => {
    noteRecentIndicator(id)
    setRecent(readIds(RECENT_KEY))
    onAdd(id)
  }

  const railRow = (id: SectionId, label: string, count: number) => (
    <button
      key={id}
      type="button"
      onClick={() => setSection(id)}
      // Spelt out, because the visible label and the count are separate
      // elements and concatenate to "Trend3" for a screen reader otherwise.
      aria-label={`${label}, ${count} indicators`}
      aria-pressed={section === id}
      className={cn(
        'flex h-7 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm leading-5 whitespace-nowrap transition-colors duration-120 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring @max-lg:w-auto @max-lg:shrink-0',
        TOUCH,
        section === id
          ? 'bg-pressed font-medium text-foreground'
          : 'text-text-2 hover:bg-raised hover:text-foreground'
      )}
    >
      <span className="truncate">{label}</span>
      <span className="shrink-0 font-mono text-xs leading-4 font-normal tabular-nums text-text-3">
        {count}
      </span>
    </button>
  )

  // In the folded row the headings stay, as small separators between the
  // groups, so the row still says which sections are the trader's own.
  const heading = (text: string) => (
    <div
      className={cn(
        MICRO,
        'px-2 pt-2 pb-1 @max-lg:shrink-0 @max-lg:self-center @max-lg:pt-0 @max-lg:pr-1 @max-lg:pb-0 @max-lg:pl-3 @max-lg:first:pl-1'
      )}
    >
      {text}
    </div>
  )

  return (
    <div
      className={SCRIM}
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      role="presentation"
    >
      {/* The list column is the first `min-w-0` in the panel; the picker's
          own tests find it that way, so the header and rail carry none. */}
      {/* Narrower than 512, as on a phone, the rail turns into one row of
          sections above the list, so the list keeps the width for names. The
          group headings stay in that row, between their sections. */}
      <div className={cn(PANEL, 'h-[440px] w-[620px] overflow-hidden')}>
        <div className="flex shrink-0 items-center justify-between gap-3 pt-3 pr-3 pb-2 pl-4">
          <h3 className="text-base leading-6 font-semibold text-foreground">Indicators</h3>
          <CloseButton onClick={onClose} />
        </div>

        <div className="shrink-0 px-4 pb-3">
          <div className="relative">
            <ChromeIcon
              id="search"
              className="pointer-events-none absolute top-1/2 left-[9px] -translate-y-1/2 text-text-3"
            />
            <input
              ref={searchRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={catalog.length ? `Search ${catalog.length} indicators` : 'Loading…'}
              aria-label="Search indicators"
              className="h-8 w-full rounded-md border border-edge bg-raised pr-[9px] pl-[33px] text-sm text-foreground outline-none transition-colors duration-120 placeholder:text-text-3 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:h-11 max-md:text-base"
            />
          </div>
        </div>

        <div className={cn('flex min-h-0 flex-1 border-t @max-lg:flex-col', RULE)}>
          {/* Rail */}
          <div
            className={cn(
              'w-[168px] shrink-0 overflow-y-auto border-r px-2 pb-2 @max-lg:flex @max-lg:w-auto @max-lg:gap-1 @max-lg:overflow-x-auto @max-lg:overflow-y-hidden @max-lg:border-r-0 @max-lg:border-b @max-lg:px-3 @max-lg:py-1.5',
              RULE
            )}
          >
            {heading('On this chart')}
            {railRow('active', 'Active', active.length)}
            {railRow('favourites', 'Favourites', favourites.length)}
            {railRow('recent', 'Recent', recent.length)}
            {heading('Yours')}
            {railRow('mine', 'My scripts', mine.length)}
            {heading('Library')}
            {railRow('all', 'All', catalog.length)}
            {categories.map(([cat, n]) => railRow(cat, cat, n))}
          </div>

          {/* List */}
          <div className="min-w-0 flex-1 overflow-y-auto pt-1 pr-3 pb-2 pl-2">
            {section === 'active' ? (
              <ActiveList active={active} onRemove={onRemove} onSettings={onSettings} />
            ) : shown.length === 0 ? (
              <p className={EMPTY}>
                {catalog.length === 0
                  ? 'Loading the indicator library…'
                  : filter
                    ? 'Nothing matches that.'
                    : section === 'favourites'
                      ? 'Star an indicator to keep it here.'
                      : section === 'mine'
                        ? 'Nothing written yet. Open the scripts panel to write a study, and it appears here the moment it compiles.'
                        : 'Nothing here yet.'}
              </p>
            ) : (
              shown.map((d) => (
                <div
                  key={d.id}
                  className={cn(
                    'group flex h-7 items-center gap-1 rounded-md pr-2 pl-0.5 transition-colors duration-120 hover:bg-raised',
                    TOUCH
                  )}
                >
                  <button
                    type="button"
                    onClick={() => toggleFavourite(d.id)}
                    aria-label={favSet.has(d.id) ? `Unstar ${d.name}` : `Star ${d.name}`}
                    aria-pressed={favSet.has(d.id)}
                    // An empty star is the button's only mark, so it is drawn
                    // in text-3, which keeps 3:1 against the panel in every look.
                    className={cn(
                      'flex size-6 shrink-0 items-center justify-center rounded-sm transition-colors duration-120 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring max-md:size-11',
                      favSet.has(d.id) ? 'text-brand' : 'text-text-3 hover:text-text-2'
                    )}
                  >
                    <ChromeIcon id={favSet.has(d.id) ? 'star-filled' : 'star'} />
                  </button>
                  <button
                    type="button"
                    onClick={() => add(d.id)}
                    className="h-full min-w-0 flex-1 truncate rounded-sm text-left text-sm leading-5 text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
                    title={`Add ${d.name}`}
                  >
                    {d.name}
                  </button>
                  <span
                    className={cn(
                      MICRO,
                      'shrink-0 opacity-0 transition-opacity duration-120 group-hover:opacity-100'
                    )}
                  >
                    {d.category}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

/** The centred line a list shows when it has nothing to list. */
const EMPTY = 'px-2 py-6 text-center text-sm leading-5 text-text-2'

/**
 * The Active section is a different thing from the library and says so: these
 * rows are instances, not descriptors, so they carry an instance id and offer
 * settings and remove rather than add. Two SMAs differ only by that id, which
 * is why the row cannot be keyed on the indicator.
 */
function ActiveList({
  active,
  onRemove,
  onSettings,
}: {
  active: { id: string; name: string }[]
  onRemove(id: string): void
  onSettings(id: string): void
}) {
  if (active.length === 0) {
    return <p className={EMPTY}>No indicators on this chart yet.</p>
  }
  return (
    <>
      {active.map((i) => (
        <div
          key={i.id}
          className={cn(
            'flex h-8 items-center gap-1 rounded-md pr-1 pl-2 transition-colors duration-120 hover:bg-raised',
            TOUCH
          )}
        >
          <span className="min-w-0 flex-1 truncate text-sm leading-5 text-foreground">
            {i.name}
          </span>
          <Button
            type="button"
            variant="secondary"
            size="xs"
            onClick={() => onSettings(i.id)}
            className="max-md:h-11 max-md:px-3"
          >
            Settings
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => onRemove(i.id)}
            className="max-md:h-11 max-md:px-3"
          >
            Remove
          </Button>
        </div>
      ))}
    </>
  )
}

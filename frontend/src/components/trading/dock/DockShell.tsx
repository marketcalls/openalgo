/**
 * The band under the chart grid: a tab strip that is the whole dock while it
 * is collapsed, and a resizable table under it while it is open.
 *
 * The resize is panelShell's gesture turned on its side: the handle is a
 * hairline on the dock's top edge, the width becomes a height, dragging up
 * makes it taller, and the value is written once, on pointerup, never per
 * frame. The tab strip is a real tablist, so the arrow keys move between
 * books and Escape can find the dock by where focus is.
 */

import { type ReactNode, useCallback, useEffect, useInsertionEffect, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { RAIL_BTN } from '../railStyles'
import { Tip } from '../Tip'
import {
  clampDockHeight,
  DOCK_MIN_HEIGHT,
  DOCK_STRIP_HEIGHT,
  DOCK_TABS,
  type DockTab,
  dockMaxHeight,
  readDockHeight,
  writeDockHeight,
} from './dockState'

/** The element Escape looks inside to decide whether the dock has focus. */
export const DOCK_ID = 'oa-trading-dock'

interface Props {
  /** The open tab, or null while the dock is collapsed to its strip. */
  tab: DockTab | null
  onTabChange(tab: DockTab | null): void
  /** A live figure beside each label. Absent means no badge, not zero. */
  counts: Partial<Record<DockTab, number>>
  /** Rendered in the open header, after the tabs: the P&L strip. */
  header?: ReactNode
  children?: ReactNode
}

function viewportHeight(): number {
  return typeof window === 'undefined' ? 800 : window.innerHeight
}

export function DockShell({ tab, onTabChange, counts, header, children }: Props) {
  const [height, setHeight] = useState(() => readDockHeight(viewportHeight()))
  const [dragging, setDragging] = useState(false)
  const heightRef = useRef(height)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    heightRef.current = height
  })
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({})

  // Detaches whatever the current drag attached to the window, for a dock
  // that is closed mid-drag and never sees its pointerup.
  const releaseRef = useRef<(() => void) | null>(null)
  useEffect(() => () => releaseRef.current?.(), [])

  /**
   * Where focus goes when the dock collapses. Escape with focus in a table
   * is the common case, and the table unmounts under it; without this the
   * next Tab restarts at the top of the document. The strip's tab for the
   * book that was open is still there, so focus lands on it, the way the
   * right rail reclaims focus for a closed panel.
   */
  const previous = useRef<DockTab | null>(tab)
  /** The book the strip's expand chevron reopens: the last one open, else the first. */
  const lastOpen = useRef<DockTab>(tab ?? DOCK_TABS[0].id)
  useEffect(() => {
    const closed = previous.current
    previous.current = tab
    if (tab !== null) lastOpen.current = tab
    if (tab !== null || closed === null) return
    if (document.activeElement === document.body) tabRefs.current[closed]?.focus()
  }, [tab])

  const startResize = useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    const startY = event.clientY
    const startHeight = heightRef.current
    const max = dockMaxHeight(viewportHeight())
    setDragging(true)
    const onMove = (e: PointerEvent) => {
      // The dock is at the bottom, so dragging up makes it taller.
      setHeight(Math.min(max, Math.max(DOCK_MIN_HEIGHT, startHeight + (startY - e.clientY))))
    }
    const onUp = () => {
      setDragging(false)
      document.body.classList.remove('select-none', 'cursor-row-resize')
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      writeDockHeight(heightRef.current)
      releaseRef.current = null
    }
    document.body.classList.add('select-none', 'cursor-row-resize')
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
    releaseRef.current = onUp
  }, [])

  /**
   * Arrow keys walk the tabs and select as they go, the tabs pattern. Home
   * and End jump. Only the selected tab (or the first, while collapsed) is
   * in the tab order, so the strip costs one stop, not four.
   */
  const onTabKey = (e: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next: number | null = null
    if (e.key === 'ArrowRight') next = (index + 1) % DOCK_TABS.length
    else if (e.key === 'ArrowLeft') next = (index - 1 + DOCK_TABS.length) % DOCK_TABS.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = DOCK_TABS.length - 1
    if (next === null) return
    e.preventDefault()
    const id = DOCK_TABS[next].id
    tabRefs.current[id]?.focus()
    onTabChange(id)
  }

  const open = tab !== null
  const focusIndex = open ? DOCK_TABS.findIndex((t) => t.id === tab) : 0

  // Underline tabs the full height of the band. The current one takes the
  // text colour and a 2px accent rule laid over the band's own hairline; the
  // collapsed strip has no current tab and draws its labels a size smaller.
  const tabs = (
    <div
      role="tablist"
      aria-label="Trading books"
      className="flex items-stretch self-stretch pl-1 max-lg:min-w-0 max-lg:flex-1"
    >
      {DOCK_TABS.map(({ id, label }, index) => {
        const selected = tab === id
        const count = counts[id]
        return (
          <button
            key={id}
            type="button"
            role="tab"
            id={`${DOCK_ID}-tab-${id}`}
            ref={(node) => {
              tabRefs.current[id] = node
            }}
            aria-selected={selected}
            aria-controls={selected ? `${DOCK_ID}-panel` : undefined}
            tabIndex={index === focusIndex ? 0 : -1}
            // Clicking the open tab collapses the dock: the strip is the
            // only control the dock has, so the tab that opened a book has
            // to be able to put it away.
            onClick={() => onTabChange(selected ? null : id)}
            onKeyDown={(e) => onTabKey(e, index)}
            className={cn(
              'relative flex shrink-0 items-center gap-1.5 font-medium whitespace-nowrap text-text-2 transition-colors duration-120 ease-out hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none',
              open ? 'px-3 text-sm max-md:px-2' : 'px-2.5 text-xs md:pointer-coarse:text-sm',
              selected &&
                'text-foreground after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:bg-brand'
            )}
          >
            {label}
            {count !== undefined && (
              <Badge variant="count" className="tabular-nums">
                {count}
              </Badge>
            )}
          </button>
        )
      })}
    </div>
  )

  // One tree for both states, with the tablist in the same slot of the same
  // row whether the dock is a strip or a panel. Two trees remounted every
  // tab button on the way from collapsed to open, and the button that had
  // just been pressed or arrowed to lost focus to body with it.
  return (
    <section
      id={DOCK_ID}
      aria-label="Trading dock"
      className={cn(
        'relative flex shrink-0 flex-col overflow-hidden border-t border-line bg-surface [--tw-border-style:var(--rule-style)]',
        // The strip is drawn at 28; on a touch screen it is the strip a finger
        // has to hit, so a tablet draws it at 36 and a phone at 44.
        !open && 'bg-canvas max-md:pointer-coarse:h-11! md:pointer-coarse:h-9!'
      )}
      style={open ? { height, maxHeight: '60vh' } : { height: DOCK_STRIP_HEIGHT }}
    >
      {open && (
        <>
          {/* biome-ignore lint/a11y/useSemanticElements: role=separator with tabindex
              and aria-valuenow is the ARIA window-splitter pattern, as in panelShell. */}
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label="Resize trading dock"
            aria-valuenow={height}
            aria-valuemin={DOCK_MIN_HEIGHT}
            aria-valuemax={dockMaxHeight(viewportHeight())}
            tabIndex={0}
            onPointerDown={startResize}
            onKeyDown={(e) => {
              const step = e.key === 'ArrowUp' ? 16 : e.key === 'ArrowDown' ? -16 : 0
              if (!step) return
              setHeight((h) => clampDockHeight(h + step, viewportHeight()))
              e.preventDefault()
            }}
            // Held-arrow auto-repeat fires about thirty times a second, so the
            // write waits for the key to come up, as the drag waits for pointerup.
            onKeyUp={() => writeDockHeight(heightRef.current)}
            onBlur={() => writeDockHeight(heightRef.current)}
            className={cn(
              'absolute inset-x-0 top-0 z-20 h-1 cursor-row-resize transition-colors duration-120 hover:bg-line-strong focus-visible:bg-brand focus-visible:outline-none motion-reduce:transition-none',
              dragging && 'bg-brand'
            )}
          />
        </>
      )}
      {/* One row on a desk: tabs, the P&L strip, the chevron. Below a landscape
          tablet the tabs take the band alone and the strip and the chevron
          wrap to a row of their own under it, on the panel's ground, so focus
          walks the screen in order: tabs, Cancel all, Close all, Collapse. The
          tablist keeps its slot either way, so nothing remounts. */}
      <div
        className={cn(
          'flex shrink-0 items-center',
          open
            ? 'flex-wrap border-b border-line bg-canvas [--tw-border-style:var(--rule-style)] lg:h-9 lg:gap-2'
            : 'min-h-0 flex-1'
        )}
      >
        <div
          className={cn(
            'flex items-stretch',
            open
              ? // On a desk the band's content box, so the accent rule lands on its hairline.
                'h-9 lg:h-full max-lg:min-w-0 max-lg:basis-full max-lg:pointer-coarse:h-11'
              : 'h-full min-w-0 flex-1'
          )}
        >
          {tabs}
        </div>
        {/* Two buttons, not one that changes its name: collapsing unmounts the
            collapse button, which is what hands focus back to the strip's tab. */}
        {open ? (
          <div className="flex min-w-0 items-center gap-2 max-lg:min-h-9 max-lg:basis-full max-lg:border-t max-lg:border-line max-lg:bg-surface max-lg:[--tw-border-style:var(--rule-style)] lg:flex-1 max-lg:pointer-coarse:min-h-11">
            <div className="flex min-w-0 flex-1 items-center justify-end gap-2 pl-2 max-lg:py-1 lg:pl-0">
              {header}
            </div>
            <Tip
              key="collapse"
              side="left"
              tip={{ title: 'Collapse', chord: 'Esc', sub: 'Back to the strip' }}
            >
              <button
                type="button"
                onClick={() => onTabChange(null)}
                className={cn(
                  RAIL_BTN,
                  'mr-1 h-7 w-7 shrink-0 max-md:pointer-coarse:size-11 md:pointer-coarse:size-9'
                )}
                aria-label="Collapse trading dock"
              >
                <ChromeIcon id="chevron-down" />
              </button>
            </Tip>
          </div>
        ) : (
          <Tip key="expand" side="left" tip={{ title: 'Expand' }}>
            <button
              type="button"
              // Focus moves to the tab first: opening swaps this button for the
              // collapse one, and focus left on it would fall to the page, where
              // Escape closes a side panel instead of the dock just opened.
              onClick={() => {
                const reopen = lastOpen.current
                tabRefs.current[reopen]?.focus()
                onTabChange(reopen)
              }}
              className={cn(
                RAIL_BTN,
                'mr-1 h-6 w-6 shrink-0 max-md:pointer-coarse:size-11 md:pointer-coarse:size-9'
              )}
              aria-label="Expand trading dock"
            >
              <ChromeIcon id="chevron-up" />
            </button>
          </Tip>
        )}
      </div>
      {open && (
        <div
          role="tabpanel"
          id={`${DOCK_ID}-panel`}
          aria-labelledby={`${DOCK_ID}-tab-${tab}`}
          className="min-h-0 flex-1 overflow-auto"
        >
          {children}
        </div>
      )}
    </section>
  )
}

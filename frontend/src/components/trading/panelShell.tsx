/**
 * The frame every right-hand panel sits in.
 *
 * Two jobs, both of which have to be identical across panels or the workspace
 * stops reading as one surface:
 *
 * - **One band.** The terminal's toolbar row is a 40px band on the canvas
 *   ground with a hairline under it, and every panel header is the same band
 *   at the same height, so a panel reads as part of the terminal's chrome
 *   rather than a card laid on top of it. The body is the surface the chart
 *   is drawn on.
 * - **A width the user owns.** A watchlist of option symbols needs more room
 *   than one of index names, and no single default serves both. The width is
 *   dragged from the panel's inner edge and remembered per panel.
 */

import { type ReactNode, useCallback, useEffect, useInsertionEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

/**
 * A panel header: the toolbar row's band, at its height, on the same canvas
 * ground with the same hairline under it (dashed in Analyze). Kept as a class
 * string rather than a component so a panel can put whatever controls it
 * likes inside it.
 */
export const PANEL_HEADER =
  'flex h-10 shrink-0 items-center gap-1 border-b border-line bg-canvas px-2 [--tw-border-style:var(--rule-style)]'

/** Narrower than this and the symbol column cannot hold an option symbol. */
const MIN_WIDTH = 260

/** Wider than this and the chart, which is the point of the page, is squeezed. */
const MAX_WIDTH = 520

function readWidth(storageKey: string, fallback: number, ceiling: number): number {
  const saved = Number(localStorage.getItem(storageKey))
  return Number.isFinite(saved) && saved >= MIN_WIDTH && saved <= ceiling ? saved : fallback
}

interface Props {
  /** Referenced by the rail button's aria-controls. */
  id: string
  /** Names the landmark, so a screen reader says more than "complementary". */
  label: string
  /** Where this panel's width is remembered. */
  storageKey: string
  defaultWidth?: number
  /**
   * The narrowest this panel's own content can be drawn at.
   *
   * The watchlist raises it as columns are added: four numeric columns need
   * about 240px between them, and without this the symbol column absorbed
   * the whole cost and collapsed to two letters. Choosing more columns
   * genuinely needs more room, so the panel grows to fit rather than
   * silently ruining the one column every row is identified by.
   */
  minWidth?: number
  /**
   * The widest this panel may be dragged.
   *
   * Raised only by a panel whose content is the thing being worked on rather
   * than a view of the market. While a trader is writing a script the panel is
   * the point of the page and the chart is the reference, which is the reverse
   * of the assumption behind the shared ceiling.
   */
  maxWidth?: number
  children: ReactNode
}

export function PanelShell({
  id,
  label,
  storageKey,
  defaultWidth = 340,
  minWidth,
  maxWidth,
  children,
}: Props) {
  const floor = Math.max(MIN_WIDTH, minWidth ?? 0)
  const ceiling = Math.max(floor, maxWidth ?? MAX_WIDTH)
  // Grow to the floor when it rises, but never shrink back: a user who
  // widened the panel and then removed a column keeps the width they chose.
  // Applied to the stored width as it is read, and while rendering after that,
  // so the panel is never drawn narrower than its floor for a frame.
  const grown = (w: number) => (w < floor ? Math.min(ceiling, floor) : w)
  const [width, setWidth] = useState(() => grown(readWidth(storageKey, defaultWidth, ceiling)))
  const [bounds, setBounds] = useState({ floor, ceiling })
  if (!Object.is(bounds.floor, floor) || !Object.is(bounds.ceiling, ceiling)) {
    setBounds({ floor, ceiling })
    setWidth(grown)
  }
  const [dragging, setDragging] = useState(false)
  const widthRef = useRef(width)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    widthRef.current = width
  })
  /**
   * Detaches whatever the current drag attached to the window.
   *
   * The drag's own pointerup normally does this, but a panel closed
   * mid-drag never sees one, and its listeners would stay attached to the
   * window holding this component's closure for the life of the page.
   */
  const releaseRef = useRef<(() => void) | null>(null)
  useEffect(() => () => releaseRef.current?.(), [])

  /**
   * Written once the gesture ends, not on every frame of it. A drag moves
   * the width dozens of times a second, and localStorage is synchronous and
   * disk-backed, so persisting per change put a write on the critical path
   * of every pointermove.
   */
  const persist = useCallback(
    (value: number) => localStorage.setItem(storageKey, String(value)),
    [storageKey]
  )

  const startResize = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      // Left button only. A right-click opens the context menu and never
      // delivers a pointerup here, which would leave the body stuck in
      // select-none with the move listener still attached.
      if (event.button !== 0) return
      event.preventDefault()
      const startX = event.clientX
      const startWidth = widthRef.current
      setDragging(true)

      // Pointer events on the window rather than the handle: the pointer routinely
      // leaves a 4px strip mid-drag, and a handle-local listener would drop the
      // gesture the moment it did.
      const onMove = (e: PointerEvent) => {
        // The panel is on the right, so dragging left makes it wider.
        const next = startWidth + (startX - e.clientX)
        setWidth(Math.min(ceiling, Math.max(floor, next)))
      }
      const onUp = () => {
        setDragging(false)
        // The gesture owns the cursor and suppresses selection for its
        // duration: without this, dragging selects the panel and chart text
        // and the cursor flickers whenever the pointer leaves the 4px strip.
        document.body.classList.remove('select-none', 'cursor-col-resize')
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        window.removeEventListener('pointercancel', onUp)
        persist(widthRef.current)
        releaseRef.current = null
      }
      document.body.classList.add('select-none', 'cursor-col-resize')
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
      // Touch cancels the gesture without a pointerup. Without this the body
      // keeps select-none and the col-resize cursor for the life of the page.
      window.addEventListener('pointercancel', onUp)
      releaseRef.current = onUp
    },
    // floor: a drag started before a column change must clamp to the new
    // minimum, not the one that was live when the pointer went down.
    [persist, floor, ceiling]
  )

  return (
    <aside
      id={id}
      aria-label={label}
      className="relative flex shrink-0 flex-col overflow-hidden border-l border-line bg-surface text-foreground [--tw-border-style:var(--rule-style)]"
      style={{ width }}
    >
      {/* The drag handle: a hairline that only announces itself on approach.
          Keyboard users get the arrow keys rather than a pointer gesture. */}
      {/* biome-ignore lint/a11y/useSemanticElements: the rule points at <hr>,
          which cannot be focusable or carry pointer handlers. role=separator
          with tabindex and aria-valuenow IS the ARIA window-splitter pattern. */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={`Resize ${label.toLowerCase()}`}
        aria-valuenow={width}
        aria-valuemin={floor}
        aria-valuemax={ceiling}
        tabIndex={0}
        onPointerDown={startResize}
        onKeyDown={(e) => {
          const step = e.key === 'ArrowLeft' ? 16 : e.key === 'ArrowRight' ? -16 : 0
          if (!step) return
          setWidth((w) => Math.min(ceiling, Math.max(floor, w + step)))
          e.preventDefault()
        }}
        // Held-arrow auto-repeat fires about thirty times a second, so the
        // write waits for the key to come up, the same way the drag waits
        // for pointerup.
        onKeyUp={() => persist(widthRef.current)}
        onBlur={() => persist(widthRef.current)}
        className={cn(
          'absolute inset-y-0 left-0 z-20 w-1 cursor-col-resize transition-colors duration-120 ease-out hover:bg-brand/40 focus-visible:bg-brand/60 focus-visible:outline-none motion-reduce:transition-none',
          dragging && 'bg-brand/60'
        )}
      />
      {children}
    </aside>
  )
}

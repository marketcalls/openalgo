/**
 * The side panel rail on the right edge of the charting terminal.
 *
 * Mirrors DrawingRail on the left, sharing its button metrics and hover label
 * through railStyles so the two edges of the workspace cannot drift apart. The
 * difference is what a click means: a drawing tool arms, a rail button here
 * opens or closes the panel beside it, and clicking the open panel's own button
 * closes it.
 */

import { useEffect, useRef } from 'react'
import { TerminalGlyph } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { type PanelId, RAIL_PANELS } from './railPanels'
import { RAIL_BTN, RAIL_BTN_ON, RAIL_GLYPH_PX, RAIL_GROUND } from './railStyles'
import { Tip } from './Tip'

// Re-exported, so whatever names a panel imports it with the rail itself.
export { isPanelId, type PanelId } from './railPanels'

interface Props {
  active: PanelId | null
  onSelect(panel: PanelId | null): void
}

export function RightRail({ active, onSelect }: Props) {
  /**
   * Where focus goes when a panel closes.
   *
   * The panel unmounts with focus inside it, so without this focus falls to
   * <body> and the next Tab restarts at the top of the document. Escape
   * closing a panel is the common case, and it happens with the keyboard.
   */
  const buttonsRef = useRef<Record<string, HTMLButtonElement | null>>({})
  const previous = useRef<PanelId | null>(active)

  useEffect(() => {
    const closed = previous.current
    previous.current = active
    if (active !== null || closed === null) return
    // Only reclaim focus if it was lost to the body with the panel.
    if (document.activeElement === document.body) buttonsRef.current[closed]?.focus()
  }, [active])

  return (
    <div className={cn('oa-rail border-l py-1', RAIL_GROUND)}>
      {RAIL_PANELS.map(({ id, label, icon, hint }) => {
        const isOpen = active === id
        return (
          <Tip
            key={id}
            side="left"
            tip={{ title: label, chord: isOpen ? 'Esc' : undefined, sub: isOpen ? 'Close' : hint }}
          >
            <div className="group relative">
              <button
                type="button"
                ref={(node) => {
                  buttonsRef.current[id] = node
                }}
                // Clicking the open panel's own button closes it. The rail is the
                // only way back to a full-width chart, so the button that opened
                // a panel has to be the button that puts it away.
                onClick={() => onSelect(isOpen ? null : id)}
                // The open panel's button sits on the accent's soft ground with
                // no edge, in every look. The utilities outrank the rail
                // stylesheet's selected state, which is shared with the
                // drawing rail.
                className={cn(
                  RAIL_BTN,
                  isOpen && [RAIL_BTN_ON, 'border-transparent bg-brand-soft']
                )}
                aria-label={label}
                aria-expanded={isOpen}
                // Only while the panel exists. Pointing aria-controls at an id
                // that is not in the document is worse than omitting it.
                aria-controls={isOpen ? `oa-panel-${id}` : undefined}
              >
                <TerminalGlyph icon={icon} size={RAIL_GLYPH_PX} />
              </button>
            </div>
          </Tip>
        )
      })}
    </div>
  )
}

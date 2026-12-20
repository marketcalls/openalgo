import { type ReactNode, useState } from 'react'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { XL_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { DraftTape } from './DraftTape'
import { MobileBottomNav } from './MobileBottomNav'
import { Navbar } from './Navbar'
import { PageHeading } from './PageHeading'
import { SideRail } from './SideRail'
import { StatusStrip } from './StatusStrip'
import { TopBar } from './TopBar'

// Clears the fixed bottom bar and the phone's home indicator.
const ABOVE_BOTTOM_BAR = 'pb-[calc(3.5rem+env(safe-area-inset-bottom))]'

/**
 * The draft tape's height, set as --tape-h on the frame's root: 4px in
 * Analyzer, where the tape runs along the top edge above the frame, and none in
 * Live. The frame height, the rail and the bars pinned under the tape count it.
 */
const TAPE_HEIGHT = '[--tape-h:0px] [.analyzer_&]:[--tape-h:0.25rem]'

/**
 * The height the frame takes from the viewport, set as --frame-h on the frame's
 * root so a flush page that fills the screen sizes itself with
 * calc(100dvh - var(--frame-h)) and fits under either navigation. From 768 it
 * is the 48 bar and the 28 status strip; the classic top bar adds its 1px rule
 * and the 40 title row. On a phone it is the app bar (48, or 49 with the top
 * bar's rule) and the space kept above the bottom bar. The draft tape adds its
 * height in Analyzer. Only the frame that scrolls with the document and keeps
 * the bottom bar sets it: a fill frame's page takes its height from the flex
 * column instead.
 */
const FRAME_HEIGHT = {
  rail: '[--frame-h:calc(7.25rem+var(--tape-h)+env(safe-area-inset-bottom))] md:[--frame-h:calc(4.75rem+var(--tape-h))]',
  top: '[--frame-h:calc(7.25rem+1px+var(--tape-h)+env(safe-area-inset-bottom))] md:[--frame-h:calc(7.25rem+1px+var(--tape-h))]',
} as const

interface AppChromeProps {
  children: ReactNode
  /**
   * For a full-screen page under FullWidthLayout: the body fills the height
   * between the bars with no padding and the page scrolls inside itself.
   * Otherwise the document scrolls and the bars stay pinned.
   */
  fill?: boolean
  /** Start with the rail at 56 on every screen, for pages that want the width (chat, charts), until the trader opens it. */
  railCollapsed?: boolean
  /** The phone bottom bar; the chat goes without it to keep its height. */
  bottomBar?: boolean
}

/**
 * The padding of the frame's main area. A fill page manages its own space. A
 * page drawn edge to edge (panels on hairlines) marks its root with
 * data-page-flush and the frame drops its padding for it, so pages do not
 * cancel it with negative margins. On a phone the space above the bottom bar
 * always stays.
 */
function mainSpacing(fill: boolean, bottomBar: boolean): string {
  if (fill) {
    return cn('flex min-h-0 flex-col overflow-hidden', bottomBar && `${ABOVE_BOTTOM_BAR} md:pb-0`)
  }
  const flush = 'has-[>[data-page-flush]]:px-0 has-[>[data-page-flush]]:pt-0'
  if (!bottomBar) return cn('p-3 xl:p-4', flush, 'has-[>[data-page-flush]]:pb-0')
  return cn(
    'p-3 xl:p-4 pb-[calc(4.25rem+env(safe-area-inset-bottom))] md:pb-3 xl:pb-4',
    flush,
    'md:has-[>[data-page-flush]]:pb-0'
  )
}

/**
 * The frame around every signed-in page: the side rail or the classic top
 * bar (Profile > Theme > Navigation), the page title, the status strip, and on
 * phones the app bar, menu sheet and bottom bar. Layout and the full-screen
 * pages that draw their own frame all use this one component, so the frame
 * cannot fork.
 */
export function AppChrome({
  children,
  fill = false,
  railCollapsed = false,
  bottomBar = true,
}: AppChromeProps) {
  const nav = useThemeStore((state) => state.nav)
  const [menuOpen, setMenuOpen] = useState(false)
  // From Tailwind's xl the rail opens to 240; below it starts folded.
  const wide = useMediaQuery(XL_UP_QUERY)
  // Until the trader folds or opens the rail it follows the screen width, and
  // pages that want the width start it folded; after that it stays as they left it.
  const railChoice = useThemeStore((state) => state.railExpanded)
  const setRailExpanded = useThemeStore((state) => state.setRailExpanded)
  const railExpanded = railChoice ?? (wide && !railCollapsed)
  const rail = nav === 'rail'

  return (
    <div
      className={cn(
        'flex flex-col bg-canvas',
        TAPE_HEIGHT,
        fill ? 'min-h-0 flex-1' : 'min-h-dvh',
        // Keyed as the bars below are chosen: anything but the rail draws the top bar.
        !fill && bottomBar && FRAME_HEIGHT[rail ? 'rail' : 'top']
      )}
    >
      {/* While the document scrolls the tape stays pinned above the bars, on
          the canvas so the page never shows between its stripes. */}
      <DraftTape className={cn(!fill && 'sticky top-0 z-40 bg-canvas')} />
      <div className={cn('flex flex-1', fill && 'min-h-0')}>
        {rail && (
          <SideRail
            expanded={railExpanded}
            onToggle={() => setRailExpanded(!railExpanded)}
            className={cn(
              'hidden md:flex',
              fill ? 'h-full' : 'sticky top-(--tape-h) h-[calc(100dvh-var(--tape-h))] self-start'
            )}
          />
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          {rail ? (
            <TopBar menuOpen={menuOpen} onMenuOpenChange={setMenuOpen} />
          ) : (
            <>
              <Navbar menuOpen={menuOpen} onMenuOpenChange={setMenuOpen} />
              <div className="hidden h-10 shrink-0 items-end bg-surface px-3 md:flex xl:px-4">
                <PageHeading />
              </div>
            </>
          )}
          <main className={cn('flex-1 bg-surface', mainSpacing(fill, bottomBar))}>{children}</main>
          {/* Only Layout's frame asks for the version: a fill frame belongs to a
              full-screen page under FullWidthLayout, which sends no app-info request. */}
          <StatusStrip
            className={cn('hidden md:flex', !fill && 'sticky bottom-0 z-30')}
            showVersion={!fill}
          />
        </div>
      </div>
      {bottomBar && <MobileBottomNav onOpenMenu={() => setMenuOpen(true)} menuOpen={menuOpen} />}
    </div>
  )
}

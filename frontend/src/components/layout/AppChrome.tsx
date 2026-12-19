import { type ReactNode, useState } from 'react'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { MobileBottomNav } from './MobileBottomNav'
import { Navbar } from './Navbar'
import { PageHeading } from './PageHeading'
import { SideRail } from './SideRail'
import { StatusStrip } from './StatusStrip'
import { TopBar } from './TopBar'

// Tailwind v4's xl: the rail opens to 240 from here and starts folded below.
const WIDE = '(min-width: 80rem)'

// Clears the fixed bottom bar and the phone's home indicator.
const ABOVE_BOTTOM_BAR = 'pb-[calc(3.5rem+env(safe-area-inset-bottom))]'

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
  /** The phone bottom bar; the chat goes without it to keep its height (decision 49). */
  bottomBar?: boolean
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
  const wide = useMediaQuery(WIDE)
  // Until the trader folds or opens the rail it follows the screen width, and
  // pages that want the width start it folded; after that it stays as they left it.
  const railChoice = useThemeStore((state) => state.railExpanded)
  const setRailExpanded = useThemeStore((state) => state.setRailExpanded)
  const railExpanded = railChoice ?? (wide && !railCollapsed)
  const rail = nav === 'rail'

  return (
    <div className={cn('flex bg-canvas', fill ? 'min-h-0 flex-1' : 'min-h-dvh')}>
      {rail && (
        <SideRail
          expanded={railExpanded}
          onToggle={() => setRailExpanded(!railExpanded)}
          className={cn('hidden md:flex', fill ? 'h-full' : 'sticky top-0 h-dvh self-start')}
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
        <main
          className={cn(
            'flex-1 bg-surface',
            fill ? 'flex min-h-0 flex-col overflow-hidden' : 'p-3 xl:p-4',
            bottomBar && fill && `${ABOVE_BOTTOM_BAR} md:pb-0`,
            bottomBar && !fill && 'pb-[calc(4.25rem+env(safe-area-inset-bottom))] md:pb-3 xl:pb-4'
          )}
        >
          {children}
        </main>
        <StatusStrip className={cn('hidden md:flex', !fill && 'sticky bottom-0 z-30')} />
      </div>
      {bottomBar && <MobileBottomNav onOpenMenu={() => setMenuOpen(true)} menuOpen={menuOpen} />}
    </div>
  )
}

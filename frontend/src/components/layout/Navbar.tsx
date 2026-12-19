import { ChevronDown } from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation } from 'react-router'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { isActiveRoute, navItems } from '@/config/navigation'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { LG_UP_QUERY, XL_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { AccountControls } from './AccountControls'
import { NavMenuSheet } from './NavMenuSheet'
import { PageHeading } from './PageHeading'
import { UpdateBadge } from './UpdateBadge'

// Desktop tab: full bar height so the current-page rule lands on the bar's
// bottom hairline. The hover ground sits on an inner 32px block, as a control
// on the canvas band fills with the surface.
const TAB =
  'group relative flex items-center whitespace-nowrap px-1 text-sm font-medium transition-colors duration-120 ease-out outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none'
const TAB_GROUND = 'flex h-8 items-center gap-1 rounded-md px-2 group-hover:bg-surface'
const TAB_IDLE = 'text-text-2 hover:text-foreground'
const TAB_CURRENT =
  'text-foreground after:absolute after:inset-x-1 after:-bottom-px after:h-0.5 after:bg-brand'

// Literal class names, so Tailwind sees them when it scans this file.
const COLLAPSE = { lg: 'hidden lg:flex', xl: 'hidden xl:flex' } as const
const BREAKPOINT_QUERY = { lg: LG_UP_QUERY, xl: XL_UP_QUERY } as const

interface NavbarProps {
  /**
   * Accepted for callers that pass it. The bar spans the full width either
   * way, because no page sits in a centred container.
   */
  fluid?: boolean
  /** The phone menu's open state, when the frame shares it with the bottom bar. */
  menuOpen?: boolean
  onMenuOpenChange?: (open: boolean) => void
}

/**
 * The Top bar navigation style (Profile > Theme): the classic row of text tabs
 * over the page, restyled. Below 768 it is the same phone bar as the side rail
 * style, with the menu button and the page title.
 */
export function Navbar({ menuOpen, onMenuOpenChange }: NavbarProps = {}) {
  const location = useLocation()
  const [ownMenuOpen, setOwnMenuOpen] = useState(false)

  const isActive = (href: string) => isActiveRoute(location.pathname, href)

  const shown = {
    lg: useMediaQuery(BREAKPOINT_QUERY.lg),
    xl: useMediaQuery(BREAKPOINT_QUERY.xl),
  }
  const overflowItems = navItems.filter((item) => item.collapseBelow && !shown[item.collapseBelow])
  const moreActive = overflowItems.some((item) => isActive(item.href))

  return (
    <nav
      aria-label="Main"
      // Pinned under the Analyzer draft tape, whose height AppChrome sets as --tape-h.
      className="sticky top-(--tape-h) z-40 w-full border-b border-line bg-canvas [--tw-border-style:var(--rule-style)]"
    >
      <div
        data-testid="navbar-row"
        className="flex h-12 w-full items-center gap-1 pr-1 pl-0.5 md:gap-4 md:pr-3 md:pl-4"
      >
        <NavMenuSheet
          open={menuOpen ?? ownMenuOpen}
          onOpenChange={onMenuOpenChange ?? setOwnMenuOpen}
        />

        {/* Logo */}
        <Link
          to="/dashboard"
          className="hidden shrink-0 items-center gap-2 rounded-md outline-ring outline-offset-2 focus-visible:outline-2 md:flex"
        >
          <img src="/logo.png" alt="OpenAlgo" className="size-6" />
          {/* The tabs need the room first; the wordmark waits for 1440. */}
          <span className="hidden text-base leading-6 font-semibold tracking-[-0.02em] font-stretch-[112.5%] min-[1440px]:inline-block">
            OpenAlgo
          </span>
        </Link>

        <PageHeading className="flex-1 md:hidden" />

        {/* Desktop Navigation: text tabs, the current page ruled on the
            bar's bottom edge.

            Labels only, no icons. Nine icon-and-label items were 986px and
            overflowed twice (issues #1384 and #1507); before that the bar fell
            back to bare icons below xl, which nobody could tell apart. Instead
            each item names the breakpoint it needs (`collapseBelow` in
            config/navigation.ts) and below that it moves under More: three
            items from md, six from lg, all ten from xl, where More goes away.

            The row is laid out with fixed spacing but rendered in whatever the
            OS resolves for the font stack while the web font loads, and the
            widest common face (DejaVu Sans, a Linux default) runs ~7% wider
            than macOS; keep slack for it. e2e/navbar-fit.spec.ts asserts the
            row never overflows. */}
        <nav aria-label="Pages" className="hidden md:flex self-stretch">
          {navItems.map((item) => {
            const active = isActive(item.href)
            const className = cn(
              TAB,
              item.collapseBelow && COLLAPSE[item.collapseBelow],
              active ? TAB_CURRENT : TAB_IDLE
            )
            // Flask-served pages (e.g. /trading) need a full page load,
            // not client-side routing.
            return item.external ? (
              <a
                key={item.href}
                href={item.href}
                className={className}
                aria-current={active ? 'page' : undefined}
              >
                <span className={TAB_GROUND}>{item.label}</span>
              </a>
            ) : (
              <Link
                key={item.href}
                to={item.href}
                className={className}
                aria-current={active ? 'page' : undefined}
              >
                <span className={TAB_GROUND}>{item.label}</span>
              </Link>
            )
          })}

          {/* Hidden by CSS from xl, where every item is in the bar. Its list is
              worked out from the same breakpoints in script, so the menu never
              holds an entry that is also showing in the bar. */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className={cn(TAB, 'xl:hidden', moreActive ? TAB_CURRENT : TAB_IDLE)}
              >
                <span className={cn(TAB_GROUND, 'pr-1.5 group-data-[state=open]:bg-pressed')}>
                  More
                  <ChevronDown aria-hidden="true" className="size-4 text-text-3" />
                </span>
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-44">
              {overflowItems.map((item) => {
                const active = isActive(item.href)
                const className = cn('cursor-pointer', active && 'bg-pressed font-medium')
                return (
                  <DropdownMenuItem key={item.href} asChild className={className}>
                    {item.external ? (
                      <a href={item.href} aria-current={active ? 'page' : undefined}>
                        {item.label}
                      </a>
                    ) : (
                      <Link to={item.href} aria-current={active ? 'page' : undefined}>
                        {item.label}
                      </Link>
                    )}
                  </DropdownMenuItem>
                )
              })}
            </DropdownMenuContent>
          </DropdownMenu>
        </nav>

        {/* Right Side: shared with the charting terminal's toolbar row. */}
        <div className="ml-auto flex shrink-0 items-center gap-1 md:gap-3">
          <UpdateBadge />
          <div className="flex items-center md:gap-1">
            <AccountControls />
          </div>
        </div>
      </div>
    </nav>
  )
}

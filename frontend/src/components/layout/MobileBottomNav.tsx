import { Menu } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import { bottomNavItems, isActiveRoute } from '@/config/navigation'
import { cn } from '@/lib/utils'

const ITEM =
  'flex min-h-[44px] min-w-0 flex-1 flex-col items-center justify-center gap-1 rounded-md transition-colors duration-120 ease-out outline-ring touch-manipulation focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none'
// The accent marks the current place; every other item stays in text-2.
const CURRENT = 'text-brand'
const IDLE = 'text-muted-foreground hover:text-foreground active:bg-pressed'

interface MobileBottomNavProps {
  /** Opens the phone menu sheet, the same one the app bar's menu button opens. */
  onOpenMenu?: () => void
  menuOpen?: boolean
}

export function MobileBottomNav({ onOpenMenu, menuOpen = false }: MobileBottomNavProps = {}) {
  const location = useLocation()
  // Menu stands for every page the four links do not name.
  const elsewhere = !bottomNavItems.some((item) => isActiveRoute(location.pathname, item.href))

  return (
    <nav
      aria-label="Quick links"
      className="md:hidden fixed bottom-0 left-0 right-0 z-50 border-t border-line bg-canvas [--tw-border-style:var(--rule-style)] safe-area-bottom"
    >
      <div className="flex h-14 items-stretch px-1">
        {bottomNavItems.map((item) => {
          const active = isActiveRoute(location.pathname, item.href)
          return (
            <Link
              key={item.href}
              to={item.href}
              className={cn(ITEM, active ? CURRENT : IDLE)}
              aria-current={active ? 'page' : undefined}
            >
              <item.icon aria-hidden="true" className="size-5" />
              <span className="text-xs leading-4 font-medium whitespace-nowrap">{item.label}</span>
            </Link>
          )
        })}
        <button
          type="button"
          onClick={onOpenMenu}
          aria-haspopup="dialog"
          aria-expanded={menuOpen}
          className={cn(ITEM, menuOpen || elsewhere ? CURRENT : IDLE)}
        >
          <Menu aria-hidden="true" className="size-5" />
          <span className="text-xs leading-4 font-medium">Menu</span>
        </button>
      </div>
    </nav>
  )
}

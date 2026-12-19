import { AccountControls } from './AccountControls'
import { NavMenuSheet } from './NavMenuSheet'
import { PageHeading } from './PageHeading'
import { UpdateBadge } from './UpdateBadge'

interface TopBarProps {
  menuOpen: boolean
  onMenuOpenChange: (open: boolean) => void
}

/**
 * The bar over the page in the side rail style: the page title, with its
 * parent for a sub-page, and the account controls. Below 768 it is the phone
 * bar, with the menu button in front of the title. No Jump to field.
 */
export function TopBar({ menuOpen, onMenuOpenChange }: TopBarProps) {
  return (
    <header
      // The fit test reads this row in either navigation style.
      data-testid="navbar-row"
      // Pinned under the Analyzer draft tape, whose height AppChrome sets as --tape-h.
      className="sticky top-(--tape-h) z-40 flex h-12 shrink-0 items-center gap-1 border-b border-line bg-canvas pr-1 pl-0.5 [--tw-border-style:var(--rule-style)] md:gap-4 md:pr-3 md:pl-4"
    >
      <NavMenuSheet open={menuOpen} onOpenChange={onMenuOpenChange} />
      <PageHeading className="flex-1" />
      <div className="flex shrink-0 items-center gap-1 md:gap-3">
        <UpdateBadge />
        <div className="flex items-center md:gap-1">
          <AccountControls />
        </div>
      </div>
    </header>
  )
}

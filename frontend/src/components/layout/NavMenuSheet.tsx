import { Menu } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'
import { navSection } from '@/config/navigation'
import { useNavGroups } from '@/hooks/useNavGroups'
import { cn } from '@/lib/utils'
import { AccountModeActions } from './AccountControls'
import { NavEntryLink } from './NavEntryLink'
import { TOOL_HREFS } from './navPlace'

const RULE = '[--tw-border-style:var(--rule-style)]'

interface NavMenuSheetProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * The phone menu: the app bar's menu button and the full-height sheet it
 * opens, holding every destination in the rail's groups plus the mode and
 * theme switches the phone bar has no room for. The bottom bar's Menu button
 * opens the same sheet, which is why its state belongs to the caller.
 */
export function NavMenuSheet({ open, onOpenChange }: NavMenuSheetProps) {
  const { pathname } = useLocation()
  const groups = useNavGroups()
  const section = navSection(
    pathname,
    groups.flatMap((group) => group.items),
    TOOL_HREFS
  )
  const close = () => onOpenChange(false)

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetTrigger asChild>
        <Button variant="ghost" size="icon-touch" className="shrink-0 md:hidden">
          <Menu aria-hidden="true" />
          <span className="sr-only">Toggle menu</span>
        </Button>
      </SheetTrigger>
      <SheetContent
        side="left"
        className="w-full gap-0 overflow-y-auto overscroll-contain bg-surface p-0 sm:max-w-sm"
        onOpenAutoFocus={(event) => {
          // Radix starts on the first control that is not a link, which here is
          // the Live and Analyze switch: an Enter or Space pressed as the sheet
          // opens would switch the server's mode. Start on Close instead.
          const sheet = event.currentTarget
          const closeButton =
            sheet instanceof HTMLElement
              ? sheet.querySelector<HTMLElement>('[data-slot="sheet-close"]')
              : null
          if (!closeButton) return
          event.preventDefault()
          closeButton.focus()
        }}
      >
        {/* Visually hidden but accessible for screen readers */}
        <SheetHeader className="sr-only">
          <SheetTitle>Navigation Menu</SheetTitle>
          <SheetDescription>Main navigation and quick access links</SheetDescription>
        </SheetHeader>

        <div className={cn('flex h-14 shrink-0 items-center border-b border-line px-4', RULE)}>
          <Link
            to="/dashboard"
            onClick={close}
            className="flex items-center gap-3 rounded-md outline-ring outline-offset-2 focus-visible:outline-2"
          >
            <img src="/logo.png" alt="OpenAlgo" className="size-6" />
            <span
              aria-hidden="true"
              className="text-base leading-6 font-semibold tracking-[-0.02em] font-stretch-[112.5%] text-foreground"
            >
              OpenAlgo
            </span>
          </Link>
        </div>

        <AccountModeActions className={cn('border-b border-line p-1', RULE)} />

        <nav aria-label="All pages" className="px-1 pb-3">
          {groups.map((group) => (
            <div key={group.label}>
              <p
                aria-hidden="true"
                className="h-8 px-3 pt-3 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]"
              >
                {group.label}
              </p>
              <ul aria-label={group.label} className="grid grid-cols-2 gap-1">
                {group.items.map((item) => {
                  const current = section?.href === item.href
                  return (
                    <li key={item.href} className="relative min-w-0">
                      {current && (
                        <span
                          aria-hidden="true"
                          className="absolute inset-y-0 left-0 z-10 w-0.5 bg-brand"
                        />
                      )}
                      <NavEntryLink
                        item={item}
                        pathname={pathname}
                        onClick={close}
                        className={cn(
                          'flex min-h-[44px] items-center gap-3 rounded-md px-3 text-sm transition-colors duration-120 ease-out outline-ring touch-manipulation focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none',
                          current
                            ? 'bg-pressed font-medium text-foreground'
                            : 'text-text-2 hover:bg-raised hover:text-foreground active:bg-pressed'
                        )}
                      >
                        <item.icon aria-hidden="true" className="size-5 shrink-0" />
                        <span className="min-w-0 truncate">{item.label}</span>
                      </NavEntryLink>
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
        </nav>
      </SheetContent>
    </Sheet>
  )
}

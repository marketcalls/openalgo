import { ExternalLink, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { type MouseEvent, useRef } from 'react'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { isOffsite, type NavItem, navSection } from '@/config/navigation'
import { useNavGroups } from '@/hooks/useNavGroups'
import { RULE } from '@/lib/classes'
import { tools } from '@/lib/tools'
import { cn } from '@/lib/utils'
import { BrandMark } from './BrandMark'
import { NavEntryLink } from './NavEntryLink'
import { TOOL_HREFS } from './navPlace'

// A second click this soon after the first belongs to it: the system's default for a double click.
const DOUBLE_CLICK_MS = 500

// Rows are 36 on tablets, where the rail is tapped, and 28 from 1280.
const ROW =
  'flex h-9 items-center gap-3 rounded-md text-sm transition-colors duration-120 ease-out outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2 motion-reduce:transition-none xl:h-7'
// On the canvas ground a hovered control takes the surface, one step up.
const IDLE = 'text-text-2 hover:bg-surface hover:text-foreground'

function RailItem({
  item,
  pathname,
  expanded,
  current,
}: {
  item: NavItem
  pathname: string
  expanded: boolean
  current: boolean
}) {
  const link = (
    <NavEntryLink
      item={item}
      pathname={pathname}
      aria-label={expanded ? undefined : item.label}
      className={cn(
        ROW,
        expanded ? 'px-2' : 'justify-center',
        current ? 'bg-pressed font-medium text-foreground' : IDLE
      )}
    >
      <item.icon aria-hidden="true" className="size-4 shrink-0" />
      {expanded && <span className="min-w-0 flex-1 truncate">{item.label}</span>}
      {expanded && item.href === '/tools' && (
        <span aria-hidden="true" className="font-mono text-xs text-text-3">
          {tools.length}
        </span>
      )}
      {expanded && isOffsite(item) && (
        <ExternalLink aria-hidden="true" className="size-4 shrink-0 text-text-3" />
      )}
    </NavEntryLink>
  )

  return (
    <li className="relative px-2">
      {current && <span aria-hidden="true" className="absolute inset-y-0 left-0 w-0.5 bg-brand" />}
      {expanded ? (
        link
      ) : (
        <Tooltip>
          <TooltipTrigger asChild>{link}</TooltipTrigger>
          <TooltipContent side="right">{item.label}</TooltipContent>
        </Tooltip>
      )}
    </li>
  )
}

interface RailToggleProps {
  expanded: boolean
  onToggle: (event: MouseEvent) => void
}

/**
 * Folds and opens the rail. Folded, there is room for one mark at the head, so
 * the logo is the button and turns into the open icon under the pointer or the
 * keyboard's focus. A finger has no hover, so a touch screen shows the icon.
 */
function RailToggle({ expanded, onToggle }: RailToggleProps) {
  const label = expanded ? 'Collapse navigation' : 'Expand navigation'
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-lg"
          onClick={onToggle}
          aria-label={label}
          className={cn('group/toggle hover:bg-surface', expanded && 'xl:size-7')}
        >
          {expanded ? (
            <PanelLeftClose aria-hidden="true" />
          ) : (
            <>
              <span className="group-hover/toggle:hidden group-focus-visible/toggle:hidden pointer-coarse:hidden">
                <BrandMark wordmark={false} />
              </span>
              <PanelLeftOpen
                aria-hidden="true"
                className="hidden group-hover/toggle:block group-focus-visible/toggle:block pointer-coarse:block"
              />
            </>
          )}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  )
}

interface SideRailProps {
  /** 240 with labels under group headings, or 56 with icons and tooltips. */
  expanded: boolean
  onToggle: () => void
  className?: string
}

/**
 * The default navigation from 768 up: every destination of the navbar and the
 * profile menu in seven groups. The page a sub-page belongs to is drawn as the
 * current place (pressed ground, accent rule at the left edge).
 */
export function SideRail({ expanded, onToggle, className }: SideRailProps) {
  const { pathname } = useLocation()
  const groups = useNavGroups()
  const section = navSection(
    pathname,
    groups.flatMap((group) => group.items),
    TOOL_HREFS
  )

  // Opening the rail puts the link to the dashboard under the pointer, where
  // the second half of a double click would leave the page and its unsaved input.
  const toggledAt = useRef(Number.NEGATIVE_INFINITY)
  const toggle = (event: MouseEvent) => {
    toggledAt.current = event.timeStamp
    onToggle()
  }
  const refuseDoubleClick = (event: MouseEvent) => {
    if (event.timeStamp - toggledAt.current < DOUBLE_CLICK_MS) event.preventDefault()
  }

  return (
    <nav
      aria-label="Main"
      data-state={expanded ? 'expanded' : 'collapsed'}
      className={cn(
        'flex shrink-0 flex-col border-r border-line bg-canvas',
        RULE,
        expanded ? 'w-60' : 'w-14',
        className
      )}
    >
      <div
        className={cn(
          'flex h-12 shrink-0 items-center border-b border-line',
          RULE,
          expanded ? 'justify-between pr-2 pl-4' : 'justify-center'
        )}
      >
        {expanded && (
          <Link
            to="/dashboard"
            onClick={refuseDoubleClick}
            className="flex items-center gap-3 rounded-md outline-ring outline-offset-2 focus-visible:outline-2"
          >
            <BrandMark />
          </Link>
        )}
        <RailToggle expanded={expanded} onToggle={toggle} />
      </div>

      {/* Its bar lies over the list and takes no width, so the rows stay centred. */}
      <ScrollArea className="min-h-0 flex-1 [&>[data-slot=scroll-area-viewport]]:overscroll-contain">
        {groups.map((group, index) => (
          <div key={group.label} className="first:pt-1 last:pb-1">
            {expanded ? (
              <p
                aria-hidden="true"
                className="h-6 px-4 pt-2 text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap text-text-3 uppercase font-stretch-[90%]"
              >
                {group.label}
              </p>
            ) : (
              index > 0 && (
                <div aria-hidden="true" className="flex h-2 items-center justify-center">
                  <div className="h-px w-6 bg-line" />
                </div>
              )
            )}
            <ul aria-label={group.label}>
              {group.items.map((item) => (
                <RailItem
                  key={item.href}
                  item={item}
                  pathname={pathname}
                  expanded={expanded}
                  current={section?.href === item.href}
                />
              ))}
            </ul>
          </div>
        ))}
      </ScrollArea>
    </nav>
  )
}

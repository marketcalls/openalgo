import { ExternalLink, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { isOffsite, type NavItem, navSection } from '@/config/navigation'
import { useNavGroups } from '@/hooks/useNavGroups'
import { tools } from '@/lib/tools'
import { cn } from '@/lib/utils'
import { NavEntryLink } from './NavEntryLink'
import { TOOL_HREFS } from './navPlace'

// Hairlines take the look's rule style, so they turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'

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
  const toggleLabel = expanded ? 'Collapse navigation' : 'Expand navigation'

  const toggle = (
    <button
      type="button"
      onClick={onToggle}
      aria-label={toggleLabel}
      className={cn(ROW, IDLE, 'w-full', expanded ? 'px-2' : 'justify-center')}
    >
      {expanded ? (
        <PanelLeftClose aria-hidden="true" className="size-4 shrink-0" />
      ) : (
        <PanelLeftOpen aria-hidden="true" className="size-4 shrink-0" />
      )}
      {expanded && <span>Collapse</span>}
    </button>
  )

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
          expanded ? 'px-4' : 'justify-center'
        )}
      >
        <Link
          to="/dashboard"
          className="flex items-center gap-3 rounded-md outline-ring outline-offset-2 focus-visible:outline-2"
        >
          <img src="/logo.png" alt="OpenAlgo" className="size-6" />
          {expanded && (
            <span
              aria-hidden="true"
              className="text-base leading-6 font-semibold tracking-[-0.02em] font-stretch-[112.5%] text-foreground"
            >
              OpenAlgo
            </span>
          )}
        </Link>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain py-1 [scrollbar-width:thin]">
        {groups.map((group, index) => (
          <div key={group.label}>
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
      </div>

      <div className={cn('flex h-10 shrink-0 items-center border-t border-line px-2', RULE)}>
        {expanded ? (
          toggle
        ) : (
          <Tooltip>
            <TooltipTrigger asChild>{toggle}</TooltipTrigger>
            <TooltipContent side="right">{toggleLabel}</TooltipContent>
          </Tooltip>
        )}
      </div>
    </nav>
  )
}

/**
 * The round icons at the top of the agent sidebar. Each says its words in a
 * tooltip and to a screen reader, is 32 px square for a mouse and 36 px for a
 * finger, and is filled while what it opens is on screen.
 */

import type { ComponentProps, ReactNode } from 'react'
import { Link } from 'react-router'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

interface IconLook {
  label: string
  /** The keys that do the same, named in the tooltip. */
  keys?: string
  /** Filled: what it opens is on screen. */
  active?: boolean
}

function iconLook({ label, keys, active = false }: IconLook) {
  return {
    variant: active ? ('default' as const) : ('ghost' as const),
    size: 'icon-sm' as const,
    'aria-label': label,
    title: keys ? `${label} (${keys})` : label,
    className: cn(
      'relative rounded-full pointer-coarse:size-9',
      !active && 'text-muted-foreground'
    ),
  }
}

interface SidebarIconButtonProps
  extends IconLook,
    Omit<ComponentProps<'button'>, 'aria-label' | 'title' | 'type' | 'className'> {
  /** A count drawn on the icon; the label already says it. */
  badge?: string | null
  children: ReactNode
}

export function SidebarIconButton({
  label,
  keys,
  active,
  badge = null,
  children,
  ...props
}: SidebarIconButtonProps) {
  return (
    <Button type="button" {...iconLook({ label, keys, active })} {...props}>
      {children}
      {badge && (
        <Badge
          aria-hidden
          data-testid="sidebar-icon-badge"
          className="pointer-events-none absolute -top-1 -right-1 h-4 min-w-4 px-1 py-0 leading-none tabular-nums ring-2 ring-background"
        >
          {badge}
        </Badge>
      )}
    </Button>
  )
}

interface SidebarIconLinkProps extends IconLook {
  to: string
  children: ReactNode
}

export function SidebarIconLink({ to, label, active = false, children }: SidebarIconLinkProps) {
  return (
    <Button asChild {...iconLook({ label, active })}>
      <Link to={to} aria-current={active ? 'page' : undefined}>
        {children}
      </Link>
    </Button>
  )
}

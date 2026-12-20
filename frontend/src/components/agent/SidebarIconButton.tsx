/**
 * The round icons at the top of the agent sidebar. Each says its words in a
 * tooltip and to a screen reader and is 32 px square for a mouse, 36 px for a
 * finger on a tablet and 44 px on a phone; a button is filled while what it
 * opens is on screen.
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
  /** Hidden on a phone's folded row, where the open list carries it instead. */
  phoneHidden?: boolean
}

function iconLook({ label, keys, active = false, phoneHidden = false }: IconLook) {
  return {
    variant: active ? ('default' as const) : ('ghost' as const),
    size: 'icon-sm' as const,
    'aria-label': label,
    title: keys ? `${label} (${keys})` : label,
    className: cn(
      // 36 for a finger on a tablet only: an unscoped pointer-coarse size comes
      // later in the CSS than max-md and would hold a phone at 36 too.
      'relative rounded-full max-md:size-11 md:pointer-coarse:size-9',
      !active && 'text-text-2',
      phoneHidden && 'max-md:hidden'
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
  phoneHidden,
  badge = null,
  children,
  ...props
}: SidebarIconButtonProps) {
  return (
    <Button type="button" {...iconLook({ label, keys, active, phoneHidden })} {...props}>
      {children}
      {badge && (
        <Badge
          aria-hidden
          variant="count"
          data-testid="sidebar-icon-badge"
          className="pointer-events-none absolute -top-1 -right-1 h-4 min-w-4 bg-pressed leading-none text-foreground tabular-nums ring-2 ring-surface"
        >
          {badge}
        </Badge>
      )}
    </Button>
  )
}

interface SidebarIconLinkProps {
  to: string
  label: string
  /** Hidden on a phone's folded row, where the open list carries it instead. */
  phoneHidden?: boolean
  children: ReactNode
}

export function SidebarIconLink({ to, label, phoneHidden, children }: SidebarIconLinkProps) {
  return (
    <Button asChild {...iconLook({ label, phoneHidden })}>
      <Link to={to}>{children}</Link>
    </Button>
  )
}

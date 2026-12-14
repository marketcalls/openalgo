/**
 * The round icons at the top of the agent sidebar. Each says its words in a
 * tooltip and to a screen reader, is 32 px square for a mouse and 36 px for a
 * finger, and is filled while what it opens is on screen.
 */

import type { ComponentProps, ReactNode } from 'react'
import { Link } from 'react-router'
import { cn } from '@/lib/utils'

const ICON =
  'relative inline-flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors outline-none hover:bg-muted hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 motion-reduce:transition-none [@media(pointer:coarse)]:size-9'

const ICON_ACTIVE = 'bg-foreground text-background hover:bg-foreground/90 hover:text-background'

function iconLook(active: boolean, className?: string): string {
  return cn(ICON, active && ICON_ACTIVE, className)
}

/** The tooltip: the words, and the keys that do the same when there are some. */
function hintOf(label: string, keys: string | undefined): string {
  return keys ? `${label} (${keys})` : label
}

function CountBadge({ text }: { text: string }) {
  return (
    <span
      aria-hidden
      data-testid="sidebar-icon-badge"
      className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-none font-semibold text-primary-foreground tabular-nums ring-2 ring-background"
    >
      {text}
    </span>
  )
}

interface SidebarIconButtonProps
  extends Omit<ComponentProps<'button'>, 'aria-label' | 'title' | 'type'> {
  label: string
  /** The keys that do the same, named in the tooltip. */
  keys?: string
  /** Filled: what it opens is on screen. */
  active?: boolean
  /** A count drawn on the icon; the label already says it. */
  badge?: string | null
  children: ReactNode
}

export function SidebarIconButton({
  label,
  keys,
  active = false,
  badge = null,
  className,
  children,
  ...props
}: SidebarIconButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={hintOf(label, keys)}
      data-active={active || undefined}
      className={iconLook(active, className)}
      {...props}
    >
      {children}
      {badge && <CountBadge text={badge} />}
    </button>
  )
}

interface SidebarIconLinkProps {
  to: string
  label: string
  active?: boolean
  children: ReactNode
}

export function SidebarIconLink({ to, label, active = false, children }: SidebarIconLinkProps) {
  return (
    <Link
      to={to}
      aria-label={label}
      title={label}
      aria-current={active ? 'page' : undefined}
      data-active={active || undefined}
      className={iconLook(active)}
    >
      {children}
    </Link>
  )
}

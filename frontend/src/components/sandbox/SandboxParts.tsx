import type * as React from 'react'
import { NavLink } from 'react-router'
import { cn } from '@/lib/utils'
import { INSET, RULE } from './sandboxLook'

/**
 * The four Sandbox pages, in the order a trader moves through them. Neutral
 * words, so the band reads the same on every market.
 */
const SECTIONS = [
  { to: '/sandbox', label: 'Sandbox Config' },
  { to: '/sandbox/mypnl', label: 'My P&L' },
  { to: '/sandbox/commissions', label: 'Charges' },
  { to: '/sandbox/calculator', label: 'Calculator' },
] as const

const ITEM =
  'relative inline-flex h-full items-center px-3 text-sm leading-5 font-medium whitespace-nowrap transition-colors after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-ring'

/**
 * The section nav under the top bar. Links, not tabs: the pages count their
 * own tabs, and the current page is marked with aria-current.
 */
export function SandboxSectionNav() {
  return (
    <nav aria-label="Sandbox" className={cn('bg-surface shrink-0 overflow-x-auto border-b', RULE)}>
      <ul className="flex h-11 w-max min-w-full items-stretch md:h-10 xl:px-1">
        {SECTIONS.map((section) => (
          <li key={section.to} className="flex">
            <NavLink
              to={section.to}
              end
              className={({ isActive }) =>
                cn(
                  ITEM,
                  isActive ? 'text-foreground after:bg-brand' : 'text-text-2 hover:text-foreground'
                )
              }
            >
              {section.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  )
}

/** The band under the section nav: the page's line and its own actions. */
export function SandboxBand({ className, children, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      className={cn(
        'bg-surface flex min-h-11 flex-wrap items-center gap-x-4 gap-y-2 border-b py-2 md:min-h-12 xl:min-h-14',
        RULE,
        INSET,
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
}

/** The page's own line in the band. */
export function SandboxBandText({ children }: { children: React.ReactNode }) {
  return <p className="text-text-2 min-w-0 flex-1 text-sm leading-5">{children}</p>
}

/**
 * A money figure that may wrap in a narrow cell. It breaks after a digit
 * group's comma, so a loss keeps its sign beside its digits (the hyphen would
 * otherwise be the only break). The text is unchanged: `<wbr>` adds no
 * characters. Its parent's [overflow-wrap:anywhere] is the last resort.
 */
export function WrappingFigure({ text }: { text: string }) {
  const groups = text.split(',')
  const nodes: React.ReactNode[] = []
  let offset = 0
  for (const [position, group] of groups.entries()) {
    const last = position === groups.length - 1
    nodes.push(last ? group : `${group},`)
    offset += group.length + 1
    if (!last) nodes.push(<wbr key={offset} />)
  }
  return <>{nodes}</>
}

/** A panel's title row on its hairline, with optional meta beside the title. */
export function SandboxPanelHead({
  title,
  meta,
  className,
  children,
}: {
  title: React.ReactNode
  meta?: React.ReactNode
  className?: string
  children?: React.ReactNode
}) {
  return (
    <div
      className={cn(
        'flex min-h-10 items-center gap-2 border-b py-2 md:min-h-9',
        RULE,
        INSET,
        className
      )}
    >
      <div className="text-foreground text-sm leading-5 font-semibold">{title}</div>
      {meta ? <div className="text-text-2 min-w-0 text-xs leading-4">{meta}</div> : null}
      {children}
    </div>
  )
}

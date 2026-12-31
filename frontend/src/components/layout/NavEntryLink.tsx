import type * as React from 'react'
import { Link } from 'react-router'
import { isActiveRoute, isOffsite, type NavItem } from '@/config/navigation'

type NavEntryLinkProps = Omit<React.ComponentProps<'a'>, 'href'> & {
  item: NavItem
  pathname: string
}

/**
 * One navigation entry as the right kind of link: a client-side route, a
 * Flask-served page that needs a full load, or another site in a new tab.
 * `aria-current` follows the exact-match rule only, so a sub-page drawn under
 * its parent never tells a screen reader it is that parent.
 */
export function NavEntryLink({ item, pathname, children, ...props }: NavEntryLinkProps) {
  const current = isActiveRoute(pathname, item.href) ? 'page' : undefined
  if (isOffsite(item)) {
    return (
      <a href={item.href} target="_blank" rel="noopener noreferrer" {...props}>
        {children}
      </a>
    )
  }
  if (item.external) {
    return (
      <a href={item.href} aria-current={current} {...props}>
        {children}
      </a>
    )
  }
  return (
    <Link to={item.href} aria-current={current} {...props}>
      {children}
    </Link>
  )
}

import { BookOpen, ChevronRight, CircleHelp, Download, ExternalLink } from 'lucide-react'
import type * as React from 'react'
import { Link } from 'react-router'
import { cn } from '@/lib/utils'
import { MICRO, RULE } from './signInStyles'

const ROW =
  'flex h-11 items-center gap-3 rounded-sm text-sm leading-5 text-foreground transition-colors hover:text-text-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring lg:h-9 [&_svg]:size-4 [&_svg]:shrink-0'

function Row({
  icon,
  label,
  trailing,
}: {
  icon: React.ReactNode
  label: string
  trailing: React.ReactNode
}) {
  return (
    <>
      <span className="text-text-2">{icon}</span>
      <span className="flex-1">{label}</span>
      <span className="text-text-3">{trailing}</span>
    </>
  )
}

/**
 * Quick Links on the server error and page-not-found pages: Documentation in
 * a new tab, FAQ and Download in the app, one row each on hairlines.
 */
export function QuickLinks() {
  const item = cn('border-t border-line', RULE)
  return (
    <div className="flex flex-col gap-2">
      <span className={MICRO}>Quick Links</span>
      <ul className="flex flex-col">
        <li className={item}>
          <a
            href="https://docs.openalgo.in"
            target="_blank"
            rel="noopener noreferrer"
            className={ROW}
          >
            <Row
              icon={<BookOpen aria-hidden="true" />}
              label="Documentation"
              trailing={<ExternalLink aria-hidden="true" />}
            />
          </a>
        </li>
        <li className={item}>
          <Link to="/faq" className={ROW}>
            <Row
              icon={<CircleHelp aria-hidden="true" />}
              label="FAQ"
              trailing={<ChevronRight aria-hidden="true" />}
            />
          </Link>
        </li>
        <li className={item}>
          <Link to="/download" className={ROW}>
            <Row
              icon={<Download aria-hidden="true" />}
              label="Download"
              trailing={<ChevronRight aria-hidden="true" />}
            />
          </Link>
        </li>
      </ul>
    </div>
  )
}

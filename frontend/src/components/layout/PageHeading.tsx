import { Fragment } from 'react'
import { useLocation } from 'react-router'
import { cn } from '@/lib/utils'
import { pageHeading } from './navPlace'

const TITLE = 'truncate text-lg leading-7 font-semibold text-foreground'

/**
 * The page title, with its parents in text-3 before it from 768 up. A page
 * with a phone title shows that one instead below 768.
 */
export function PageHeading({ className }: { className?: string }) {
  const { pathname } = useLocation()
  const { title, phoneTitle, parents } = pageHeading(pathname)
  const trail = parents.length > 1
  // In a trail the title keeps its width, up to the whole row, and is laid
  // out first so it always stays on the row.
  const titleClass = cn(TITLE, trail && 'order-first max-w-full shrink-0')

  return (
    <div
      className={cn(
        'flex min-w-0 items-baseline gap-2',
        // A trail is laid out from the title outwards, right to left, and
        // what does not fit wraps onto a second line that the fixed height
        // clips. So each parent first shrinks to a letter and an ellipsis,
        // then the outermost drops out whole with its slash, and the row
        // never starts with a bare slash. One parent stays whole and the
        // title truncates, as before.
        trail && 'h-7 flex-row-reverse flex-wrap justify-end overflow-clip',
        className
      )}
    >
      {trail
        ? parents.map((parent, index) => (
            <span
              key={parent}
              // Outermost last in the layout order, so it is the first to wrap.
              style={{ order: -index }}
              className="hidden max-w-max grow basis-0 grid-cols-[minmax(--spacing(6),max-content)_auto] items-baseline gap-2 text-sm text-text-3 md:grid"
            >
              <span className="truncate" title={parent}>
                {parent}
              </span>
              <span aria-hidden="true">/</span>
            </span>
          ))
        : parents.map((parent) => (
            <Fragment key={parent}>
              <span className="hidden shrink-0 text-sm whitespace-nowrap text-text-3 md:inline">
                {parent}
              </span>
              <span aria-hidden="true" className="hidden text-sm text-text-3 md:inline">
                /
              </span>
            </Fragment>
          ))}
      {phoneTitle ? (
        <>
          <span className={cn(TITLE, 'md:hidden')}>{phoneTitle}</span>
          <span className={cn(titleClass, 'hidden md:block')}>{title}</span>
        </>
      ) : (
        <span className={titleClass}>{title}</span>
      )}
    </div>
  )
}

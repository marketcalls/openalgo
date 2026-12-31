import type { LucideIcon } from 'lucide-react'

/** The element the title renders as, so it can follow the heading levels of the page around it. */
type EmptyStateTitleElement = 'h2' | 'h3' | 'h4' | 'p'

type EmptyStateProps = {
  icon: LucideIcon
  title: string
  /** The line under the title; a page with none leaves it out and no empty line is drawn. */
  description?: string
  action?: React.ReactNode // Optional action button
  /**
   * The title's element; `h3` unless a page asks otherwise. A page with no `h2`
   * under its `h1` passes `p`, so the empty state does not skip a heading level.
   */
  titleAs?: EmptyStateTitleElement
}

function EmptyState({ icon: Icon, title, description, action, titleAs = 'h3' }: EmptyStateProps) {
  const Title = titleAs
  return (
    <div
      data-slot="empty-state"
      className="flex flex-col items-center justify-center px-6 py-8 text-center"
    >
      <Icon className="text-text-3 size-6" />
      <Title className="text-foreground pt-3 text-sm leading-5 font-medium">{title}</Title>
      {description ? (
        <p className="text-text-2 max-w-[440px] pt-1 text-xs leading-4">{description}</p>
      ) : null}
      {action ? <div className="flex pt-4">{action}</div> : null}
    </div>
  )
}

export { EmptyState }

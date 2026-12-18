import type { LucideIcon } from 'lucide-react'

type EmptyStateProps = {
  icon: LucideIcon
  title: string
  description: string
  action?: React.ReactNode // Optional action button
}

function EmptyState({ icon: Icon, title, description, action }: EmptyStateProps) {
  return (
    <div
      data-slot="empty-state"
      className="flex flex-col items-center justify-center px-6 py-8 text-center"
    >
      <Icon className="text-text-3 size-6" />
      <h3 className="text-foreground pt-3 text-sm leading-5 font-medium">{title}</h3>
      <p className="text-text-2 max-w-[440px] pt-1 text-xs leading-4">{description}</p>
      {action ? <div className="flex pt-4">{action}</div> : null}
    </div>
  )
}

export { EmptyState }

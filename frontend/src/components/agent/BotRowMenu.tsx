import {
  Archive,
  Brain,
  Download,
  MoreHorizontal,
  NotebookText,
  Pencil,
  Trash2,
} from 'lucide-react'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'

export interface BotRowMenuProps {
  name: string
  open: boolean
  onOpenChange: (open: boolean) => void
  className?: string
  /** Editing and deleting wait while it is set. */
  busy?: boolean
  /** Each action shows only when it is given. */
  onEditProfile?: () => void
  onOpenMemory?: () => void
  onOpenJournal?: () => void
  onExport?: () => void
  onArchive?: () => void
  onDelete?: () => void
}

/** A bot's actions in the sidebar, from its "..." button or a right-click on its row. */
export function BotRowMenu({
  name,
  open,
  onOpenChange,
  className,
  busy = false,
  onEditProfile,
  onOpenMemory,
  onOpenJournal,
  onExport,
  onArchive,
  onDelete,
}: BotRowMenuProps) {
  if (!onEditProfile && !onOpenMemory && !onOpenJournal && !onExport && !onArchive && !onDelete) {
    return null
  }
  const label = `Actions for ${name}`
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange} modal={false}>
      <DropdownMenuTrigger
        aria-label={label}
        title={label}
        className={cn(
          // No outline-none: it sets the outline style focus-visible:outline-2 reads to none.
          'flex size-7 shrink-0 items-center justify-center rounded-md text-text-3 hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring data-[state=open]:bg-pressed data-[state=open]:text-foreground data-[state=open]:opacity-100 max-md:size-11 md:pointer-coarse:size-9',
          className
        )}
      >
        <MoreHorizontal className="h-3.5 w-3.5" aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-[180px]">
        {onEditProfile && (
          <DropdownMenuItem disabled={busy} onSelect={onEditProfile}>
            <Pencil aria-hidden />
            Edit profile
          </DropdownMenuItem>
        )}
        {onOpenMemory && (
          <DropdownMenuItem onSelect={onOpenMemory}>
            <Brain aria-hidden />
            Memory
          </DropdownMenuItem>
        )}
        {onOpenJournal && (
          <DropdownMenuItem onSelect={onOpenJournal}>
            <NotebookText aria-hidden />
            Journal
          </DropdownMenuItem>
        )}
        {onExport && (
          <DropdownMenuItem onSelect={onExport}>
            <Download aria-hidden />
            Export
          </DropdownMenuItem>
        )}
        {(onArchive || onDelete) && <DropdownMenuSeparator />}
        {onArchive && (
          <DropdownMenuItem disabled={busy} onSelect={onArchive}>
            <Archive aria-hidden />
            Archive
          </DropdownMenuItem>
        )}
        {onDelete && (
          <DropdownMenuItem variant="destructive" disabled={busy} onSelect={onDelete}>
            <Trash2 aria-hidden />
            Delete
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

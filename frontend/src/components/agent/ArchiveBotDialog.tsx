import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { agentErrorMessage, agentQueryKeys, type Bot, updateBot } from '@/api/agent'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'

/** Puts a bot away, or brings it back; the bot lists are read again either way. */
export function useArchiveBot(onDone?: (bot: Bot) => void) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, archived }: { id: number; archived: boolean }) =>
      updateBot(id, { archived }),
    onSuccess: (bot) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots() })
      onDone?.(bot)
    },
  })
}

export interface ArchiveBotDialogProps {
  /** The bot to archive; null keeps the dialog closed. */
  bot: Pick<Bot, 'id' | 'name'> | null
  onClose: () => void
  onArchived: (id: number) => void
}

/** Asks before a bot leaves the sidebar; its chats are kept for when it is restored. */
export function ArchiveBotDialog({ bot, onClose, onArchived }: ArchiveBotDialogProps) {
  const archive = useArchiveBot((archived) => {
    onClose()
    onArchived(archived.id)
  })
  return (
    <AlertDialog
      open={bot !== null}
      onOpenChange={(open) => {
        if (open || archive.isPending) return
        archive.reset()
        onClose()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Archive {bot?.name}?</AlertDialogTitle>
          <AlertDialogDescription>
            {bot?.name} leaves the sidebar, and every chat is kept. Restore it any time from
            Archived bots.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {archive.error ? (
          <p
            role="alert"
            className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>{agentErrorMessage(archive.error, 'Could not archive the bot')}</span>
          </p>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={archive.isPending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={(event) => {
              event.preventDefault()
              if (bot) archive.mutate({ id: bot.id, archived: true })
            }}
            disabled={archive.isPending}
          >
            {archive.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
            Archive
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

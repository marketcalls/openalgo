import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { agentErrorMessage, agentQueryKeys, type Bot, deleteBot } from '@/api/agent'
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

export interface DeleteBotDialogProps {
  /** The bot to delete; null keeps the dialog closed. */
  bot: Pick<Bot, 'id' | 'name'> | null
  builtinName: string
  onClose: () => void
  onDeleted: (id: number) => void
}

/** Asks before a bot is deleted; its chats move to the built-in bot. */
export function DeleteBotDialog({ bot, builtinName, onClose, onDeleted }: DeleteBotDialogProps) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: (id: number) => deleteBot(id),
    onSuccess: (_result, id) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots() })
      void queryClient.invalidateQueries({ queryKey: [...agentQueryKeys.all, 'conversations'] })
      onClose()
      onDeleted(id)
    },
  })
  return (
    <AlertDialog
      open={bot !== null}
      onOpenChange={(open) => {
        if (open || remove.isPending) return
        remove.reset()
        onClose()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete {bot?.name}?</AlertDialogTitle>
          <AlertDialogDescription>Its chats stay, under {builtinName}.</AlertDialogDescription>
        </AlertDialogHeader>
        {remove.error ? (
          <p
            role="alert"
            className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>{agentErrorMessage(remove.error, 'Could not delete the bot')}</span>
          </p>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={(event) => {
              event.preventDefault()
              if (bot) remove.mutate(bot.id)
            }}
            disabled={remove.isPending}
          >
            {remove.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
            Delete
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

import { AlertCircle, Archive, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { agentErrorMessage, type Bot } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useArchiveBot } from './ArchiveBotDialog'
import { BotAvatar } from './BotAvatar'

export interface ArchivedBotsProps {
  /** Every bot; the archived ones are listed. */
  bots: readonly Bot[]
  busy?: boolean
  onDeleteBot?: (bot: Bot) => void
}

/** The sidebar's way back to archived bots: restore one, or delete it for good. */
export function ArchivedBots({ bots, busy = false, onDeleteBot }: ArchivedBotsProps) {
  const [open, setOpen] = useState(false)
  const restore = useArchiveBot()
  const archived = bots.filter((bot) => bot.archived)
  if (archived.length === 0) return null
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="w-full justify-start text-muted-foreground"
        onClick={() => setOpen(true)}
      >
        <Archive className="h-4 w-4" aria-hidden />
        {archived.length} archived
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-[min(420px,calc(100%-2rem))] gap-3 sm:max-w-[420px]">
          <DialogHeader>
            <DialogTitle>Archived bots</DialogTitle>
            <DialogDescription>Their chats are kept until you delete a bot.</DialogDescription>
          </DialogHeader>
          <ul className="-mx-1 space-y-0.5">
            {archived.map((bot) => (
              <li key={bot.id} className="flex items-center gap-2.5 rounded-lg px-1 py-1.5">
                <BotAvatar
                  color={bot.color}
                  faceColor={bot.face_color}
                  shape={bot.shape}
                  size={28}
                  animated={false}
                />
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{bot.name}</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7"
                  aria-label={`Restore ${bot.name}`}
                  disabled={busy || restore.isPending}
                  onClick={() => restore.mutate({ id: bot.id, archived: false })}
                >
                  Restore
                </Button>
                {onDeleteBot && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className="size-7 text-muted-foreground hover:text-destructive"
                    aria-label={`Delete ${bot.name}`}
                    title="Delete"
                    disabled={busy}
                    onClick={() => {
                      setOpen(false)
                      onDeleteBot(bot)
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden />
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {restore.error ? (
            <p
              role="alert"
              className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              <span>{agentErrorMessage(restore.error, 'Could not restore the bot')}</span>
            </p>
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

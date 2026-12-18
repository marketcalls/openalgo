import { type UseQueryResult, useMutation, useQuery } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { useId, useState } from 'react'
import { agentErrorMessage, agentQueryKeys, type BotMemory, getBotMemory } from '@/api/agent'
import {
  exportAgent,
  getTransferSummary,
  type TransferSummary,
  transferQueryKeys,
} from '@/api/agentTransfer'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { formatBytes } from '@/lib/agent/attachments'
import { downloadBlob } from '@/lib/agent/cardImage'
import { type MemoryBot, memoryOwner } from '@/lib/agent/memory'
import { counted } from '@/lib/agent/transfer'

export interface ExportBotDialogProps {
  /** The bot to export; null keeps the dialog closed. */
  bot: MemoryBot | null
  onClose: () => void
}

/** Saves one bot as an agent file: its definition, skills and routines, its memory and chats when ticked. */
export function ExportBotDialog({ bot, onClose }: ExportBotDialogProps) {
  return (
    <Dialog
      open={bot !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent className="sm:max-w-md">
        {bot ? <ExportForm key={memoryOwner(bot)} bot={bot} onDone={onClose} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function memoryHint(notes: UseQueryResult<BotMemory>): string {
  if (notes.isPending) return 'Reading its notes.'
  if (notes.isError) return 'Could not read its notes.'
  const lines = notes.data.lines
  const held = lines === 0 ? 'No notes yet' : counted(lines, ['line', 'lines'])
  return `${held}, and its journal. Secrets are masked; whoever has the file can read them.`
}

function chatsHint(summary: UseQueryResult<TransferSummary>): string {
  if (summary.isPending) return 'Counting its chats.'
  const totals = summary.data?.bot_chats
  if (!totals) return 'Could not count its chats.'
  if (totals.count === 0) return 'It has no chats yet.'
  return `${counted(totals.count, ['chat', 'chats'])}, about ${formatBytes(totals.bytes)}.`
}

function ExportForm({ bot, onDone }: { bot: MemoryBot; onDone: () => void }) {
  const owner = memoryOwner(bot)
  const memoryId = useId()
  const chatsId = useId()
  const [withMemory, setWithMemory] = useState(false)
  const [withChats, setWithChats] = useState(false)
  const notes = useQuery({
    queryKey: agentQueryKeys.botMemory(owner),
    queryFn: () => getBotMemory(owner),
  })
  const summary = useQuery({
    queryKey: transferQueryKeys.summary(owner),
    queryFn: () => getTransferSummary(owner),
  })
  const hasChats = (summary.data?.bot_chats?.count ?? 0) > 0
  const save = useMutation({
    mutationFn: () => exportAgent({ bot: owner, memory: withMemory, chats: withChats && hasChats }),
    onSuccess: (file) => {
      downloadBlob(file.blob, file.fileName)
      onDone()
    },
  })

  return (
    <>
      <DialogHeader>
        <DialogTitle>Export {bot.name}</DialogTitle>
        <DialogDescription>
          The file holds its name, look, job, instructions, tools, learned skills, routines and
          watches, and the uploaded skills it has on. Keys, its model and its connectors' sign-ins
          stay here.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-3">
        <div className="flex items-start gap-2.5">
          <Checkbox
            id={memoryId}
            checked={withMemory}
            onCheckedChange={(checked) => setWithMemory(checked === true)}
            className="mt-0.5"
          />
          <label htmlFor={memoryId} className="text-sm leading-5">
            Include its memory
            <span className="block text-xs text-muted-foreground">{memoryHint(notes)}</span>
          </label>
        </div>
        <div className="flex items-start gap-2.5">
          <Checkbox
            id={chatsId}
            checked={withChats && hasChats}
            disabled={!hasChats}
            onCheckedChange={(checked) => setWithChats(checked === true)}
            className="mt-0.5"
          />
          <label htmlFor={chatsId} className="text-sm leading-5">
            Include its chats
            <span className="block text-xs text-muted-foreground">{chatsHint(summary)}</span>
          </label>
        </div>
      </div>
      {save.error ? (
        <p
          role="alert"
          className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>{agentErrorMessage(save.error, 'Could not export the bot')}</span>
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onDone} disabled={save.isPending}>
          Cancel
        </Button>
        <Button type="button" onClick={() => save.mutate()} disabled={save.isPending}>
          {save.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
          Export
        </Button>
      </DialogFooter>
    </>
  )
}

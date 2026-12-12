import { type UseQueryResult, useMutation, useQuery } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { useId, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BotMemory,
  exportBot,
  getBotMemory,
} from '@/api/agent'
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
import { downloadBlob } from '@/lib/agent/cardImage'
import { type MemoryBot, memoryOwner } from '@/lib/agent/memory'

export interface ExportBotDialogProps {
  /** The bot to export; null keeps the dialog closed. */
  bot: MemoryBot | null
  onClose: () => void
}

/** Saves a bot to a file: its definition, and its notes only when they are ticked. */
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
  if (lines === 0) return 'It has no notes yet.'
  return `${lines} ${lines === 1 ? 'line' : 'lines'}, secrets masked. Whoever has the file can read them.`
}

function ExportForm({ bot, onDone }: { bot: MemoryBot; onDone: () => void }) {
  const owner = memoryOwner(bot)
  const checkboxId = useId()
  const [withMemory, setWithMemory] = useState(false)
  const notes = useQuery({
    queryKey: agentQueryKeys.botMemory(owner),
    queryFn: () => getBotMemory(owner),
  })
  const hasNotes = (notes.data?.lines ?? 0) > 0
  const save = useMutation({
    mutationFn: () => exportBot(owner, withMemory && hasNotes),
    onSuccess: (file) => {
      downloadBlob(new Blob([file.text], { type: 'application/json' }), file.fileName)
      onDone()
    },
  })

  return (
    <>
      <DialogHeader>
        <DialogTitle>Export {bot.name}</DialogTitle>
        <DialogDescription>
          The file holds its name, look, job, instructions, tools and skills. Its chats, journal,
          model, connectors and trading switches stay here.
        </DialogDescription>
      </DialogHeader>
      <div className="flex items-start gap-2.5">
        <Checkbox
          id={checkboxId}
          checked={withMemory && hasNotes}
          disabled={!hasNotes}
          onCheckedChange={(checked) => setWithMemory(checked === true)}
          className="mt-0.5"
        />
        <label htmlFor={checkboxId} className="text-sm leading-5">
          Include its memory
          <span className="block text-xs text-muted-foreground">{memoryHint(notes)}</span>
        </label>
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

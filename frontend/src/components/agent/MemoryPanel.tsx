/**
 * A bot's memory: the notes every chat with it reads, which the trader can edit,
 * and its changes, the latest of which can be undone.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2, Undo2 } from 'lucide-react'
import { useId, useState } from 'react'
import {
  type BotMemory,
  type BotMemoryChange,
  agentErrorMessage,
  agentQueryKeys,
  getBotMemory,
  getBotMemoryChanges,
  saveBotMemory,
  undoBotMemoryChange,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import {
  changeActor,
  isMemoryConflict,
  type MemoryBot,
  memoryNearlyFull,
  memoryOwner,
  memoryUsage,
} from '@/lib/agent/memory'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'
import { BotAvatar } from './BotAvatar'

export interface MemoryPanelProps {
  open: boolean
  bot: MemoryBot | null
  onOpenChange: (open: boolean) => void
}

export function MemoryPanel({ open, bot, onOpenChange }: MemoryPanelProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
        {/* Keyed so each bot starts from its own notes. */}
        {open && bot && <MemoryForm key={memoryOwner(bot)} bot={bot} />}
      </SheetContent>
    </Sheet>
  )
}

function MemoryForm({ bot }: { bot: MemoryBot }) {
  const owner = memoryOwner(bot)
  const client = useQueryClient()
  const notesId = useId()
  const memory = useQuery({
    queryKey: agentQueryKeys.botMemory(owner),
    queryFn: () => getBotMemory(owner),
    staleTime: 0,
  })
  const changes = useQuery({
    queryKey: agentQueryKeys.botMemoryChanges(owner),
    queryFn: () => getBotMemoryChanges(owner),
    staleTime: 0,
  })
  const [draft, setDraft] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)

  const stored = (saved: BotMemory) => {
    client.setQueryData(agentQueryKeys.botMemory(owner), saved)
    void client.invalidateQueries({ queryKey: agentQueryKeys.botMemoryChanges(owner) })
    setDraft(null)
    setConflict(false)
  }
  const save = useMutation({
    mutationFn: async ({ latest }: { latest: boolean }) => {
      const revision = latest ? (await getBotMemory(owner)).revision : (memory.data?.revision ?? 0)
      return saveBotMemory(owner, draft ?? '', revision)
    },
    onSuccess: stored,
    onError: (error) => setConflict(isMemoryConflict(error)),
  })
  const undo = useMutation({
    mutationFn: (change: BotMemoryChange) =>
      undoBotMemoryChange(owner, change.id, memory.data?.revision ?? 0),
    onSuccess: stored,
    onError: () => void memory.refetch(),
  })

  const notes = memory.data?.notes ?? ''
  const shown = draft ?? notes
  const dirty = draft !== null && draft !== notes
  const reload = () => {
    setDraft(null)
    setConflict(false)
    save.reset()
    void memory.refetch()
    void changes.refetch()
  }
  const failure =
    (!conflict && save.error && agentErrorMessage(save.error, 'Could not save the memory')) ||
    (undo.error && agentErrorMessage(undo.error, 'Could not undo the change')) ||
    (memory.error && agentErrorMessage(memory.error, 'Could not load the memory'))

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(event) => {
        event.preventDefault()
        if (dirty) save.mutate({ latest: false })
      }}
    >
      <SheetHeader className="flex-row items-center gap-3 border-b border-border px-5 py-4">
        <BotAvatar name={bot.name} color={bot.color} />
        <div className="min-w-0">
          <SheetTitle className="truncate">{bot.name}'s memory</SheetTitle>
          <SheetDescription className="text-xs">
            What it keeps across its chats. Every chat with it reads these notes.
          </SheetDescription>
        </div>
      </SheetHeader>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        {memory.isPending ? (
          <Skeleton className="h-48 w-full" />
        ) : (
          <div className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2">
              <Label htmlFor={notesId}>Notes</Label>
              {memory.data && (
                <span
                  className={cn(
                    'text-[11px] text-muted-foreground',
                    memoryNearlyFull(memory.data) && 'text-amber-700 dark:text-amber-400'
                  )}
                >
                  {memoryUsage(memory.data)}
                </span>
              )}
            </div>
            <Textarea
              id={notesId}
              value={shown}
              onChange={(event) => setDraft(event.target.value)}
              rows={14}
              className="font-mono text-xs"
              placeholder="Nothing yet. Ask the bot to remember something, or write a fact here, one per line."
            />
            {memory.data !== undefined && memory.data.archived > 0 && (
              <p className="text-[11px] text-muted-foreground">
                {memory.data.archived} older {memory.data.archived === 1 ? 'entry' : 'entries'}{' '}
                moved out to make room. No chat reads them.
              </p>
            )}
          </div>
        )}

        {conflict && (
          <div className="space-y-2 rounded-lg border border-amber-500/40 p-3" role="alert">
            <p className="text-sm">{bot.name} changed its memory while you were editing.</p>
            <div className="flex gap-2">
              <Button type="button" size="sm" variant="outline" onClick={reload}>
                Reload
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => save.mutate({ latest: true })}
                disabled={save.isPending}
              >
                Overwrite with mine
              </Button>
            </div>
          </div>
        )}
        {failure && (
          <p className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>{failure}</span>
          </p>
        )}

        <section aria-label="Changes" className="space-y-2">
          <h3 className="text-sm font-medium">Changes</h3>
          {changes.isPending ? (
            <Skeleton className="h-10 w-full" />
          ) : (changes.data ?? []).length === 0 ? (
            <p className="text-[11px] text-muted-foreground">No changes yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {(changes.data ?? []).map((change) => (
                <li key={change.id} className="flex items-start gap-2 text-xs">
                  <div className="min-w-0 flex-1">
                    <p className="break-words">{change.summary}</p>
                    <p className="text-[11px] text-muted-foreground">
                      {changeActor(change)}, {formatRelative(change.at)}
                    </p>
                  </div>
                  {change.revision === memory.data?.revision && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => undo.mutate(change)}
                      disabled={dirty || undo.isPending}
                      title={dirty ? 'Save or discard your edit first' : undefined}
                    >
                      <Undo2 className="h-3.5 w-3.5" aria-hidden />
                      Undo
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <SheetFooter className="flex-row items-center justify-end gap-2 border-t border-border px-5 py-3">
        {dirty && (
          <Button type="button" variant="ghost" onClick={reload}>
            Discard
          </Button>
        )}
        <Button type="submit" disabled={!dirty || save.isPending}>
          {save.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
          Save
        </Button>
      </SheetFooter>
    </form>
  )
}

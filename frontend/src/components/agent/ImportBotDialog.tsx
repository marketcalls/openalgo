import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import type { ReactNode } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type Bot,
  type BotFilePreview,
  checkBotFile,
  importBot,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { BotAvatar } from './BotAvatar'

export interface ImportBotDialogProps {
  /** The chosen bot file; null keeps the dialog closed. */
  file: File | null
  onClose: () => void
  onImported: (bot: Bot) => void
}

/** Shows what a bot file holds, as the server read it, before the bot is added. */
export function ImportBotDialog({ file, onClose, onImported }: ImportBotDialogProps) {
  return (
    <Dialog
      open={file !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent className="sm:max-w-md">
        {file ? (
          <ImportForm
            key={`${file.name}:${file.size}:${file.lastModified}`}
            file={file}
            onCancel={onClose}
            onImported={onImported}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

interface ImportFormProps {
  file: File
  onCancel: () => void
  onImported: (bot: Bot) => void
}

function ImportForm({ file, onCancel, onImported }: ImportFormProps) {
  const checked = useQuery({
    queryKey: [...agentQueryKeys.all, 'bot-file', file.name, file.size, file.lastModified],
    queryFn: () => checkBotFile(file),
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
  })
  const queryClient = useQueryClient()
  const add = useMutation({
    mutationFn: () => importBot(file),
    onSuccess: (bot) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots(), exact: true })
      onImported(bot)
    },
  })
  const error = checked.error ?? add.error

  return (
    <>
      <DialogHeader>
        <DialogTitle>Import a bot</DialogTitle>
        <DialogDescription>{file.name}</DialogDescription>
      </DialogHeader>
      {checked.data ? <FilePreview shown={checked.data} /> : null}
      {checked.isPending ? <Skeleton className="h-40 w-full" /> : null}
      {error ? (
        <p
          role="alert"
          className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>
            {agentErrorMessage(
              error,
              checked.error ? 'Could not read the file' : 'Could not import the bot'
            )}
          </span>
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={add.isPending}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={() => add.mutate()}
          disabled={!checked.data || add.isPending}
        >
          {add.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
          Import
        </Button>
      </DialogFooter>
    </>
  )
}

function listed(items: readonly string[] | null, all: string): string {
  if (items === null) return all
  return items.length === 0 ? 'None' : items.join(', ')
}

function FilePreview({ shown }: { shown: BotFilePreview }) {
  const lines = shown.memory_lines
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <BotAvatar
          color={shown.color}
          faceColor={shown.face_color}
          shape={shown.shape}
          size={44}
          labelled={false}
        />
        <div className="min-w-0">
          <p className="truncate font-medium">{shown.name}</p>
          {shown.description ? (
            <p className="text-xs text-muted-foreground">{shown.description}</p>
          ) : null}
        </div>
      </div>
      <dl className="grid grid-cols-[6rem_1fr] gap-x-3 gap-y-1.5 text-sm">
        <Fact term="Tools">{listed(shown.toolkits, 'All tools')}</Fact>
        <Fact term="Skills">{listed(shown.skills, 'None')}</Fact>
        <Fact term="Memory">
          {lines === 0 ? 'None' : `${lines} ${lines === 1 ? 'line' : 'lines'}`}
        </Fact>
        <Fact term="Instructions">
          {shown.instructions ? (
            <span className="block max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/60 px-2 py-1.5 text-xs">
              {shown.instructions}
            </span>
          ) : (
            'None'
          )}
        </Fact>
      </dl>
      <p className="text-xs text-muted-foreground">
        It arrives with trading off. Read its instructions before you let it trade.
      </p>
    </div>
  )
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{term}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

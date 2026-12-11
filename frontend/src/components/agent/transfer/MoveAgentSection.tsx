/**
 * The Move your agent section of Agent settings: save every bot and what each
 * learned as one file, bring a file in after reading what it adds, and ask
 * another assistant for its own export.
 */

import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { type ChangeEvent, useId, useRef, useState } from 'react'
import { agentErrorMessage } from '@/api/agent'
import {
  exportAgent,
  folderUpload,
  getAssistantPrompt,
  getTransferSummary,
  type TransferUpload,
  transferQueryKeys,
} from '@/api/agentTransfer'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { formatBytes } from '@/lib/agent/attachments'
import { downloadBlob } from '@/lib/agent/cardImage'
import { copyText, counted } from '@/lib/agent/transfer'
import { SettingsGroup, SettingsItem } from '../config/SettingsList'
import { TransferImport } from './TransferImport'

/** Not in the DOM typings, and read by every current browser. */
const FOLDER_PICKER: Record<string, string> = { webkitdirectory: '' }
const FILE_TYPES = '.zip,.json,.md,.txt,application/zip,application/json,text/plain,text/markdown'

export function MoveAgentSection() {
  const [upload, setUpload] = useState<{ value: TransferUpload; key: string } | null>(null)
  const choose = (value: TransferUpload, key: string) => setUpload({ value, key })

  return (
    <div className="space-y-8">
      <ExportGroup />
      <ImportGroup onUpload={choose} />
      <AssistantGroup onUpload={choose} />
      <ImportDialog upload={upload} onClose={() => setUpload(null)} />
    </div>
  )
}

function chatsHint(count: number, messages: number, bytes: number): string {
  if (count === 0) return 'There are no chats yet.'
  return `${counted(count, ['chat', 'chats'])}, ${counted(messages, ['message', 'messages'])}, about ${formatBytes(bytes)} before packing.`
}

function ExportGroup() {
  const checkboxId = useId()
  const [withChats, setWithChats] = useState(false)
  const summary = useQuery({
    queryKey: transferQueryKeys.summary(),
    queryFn: () => getTransferSummary(),
  })
  const save = useMutation({
    mutationFn: () => exportAgent({ memory: true, chats: withChats }),
    onSuccess: (file) => downloadBlob(file.blob, file.fileName),
  })
  const shown = summary.data
  const status = shown
    ? `${counted(shown.bots, ['bot', 'bots'])} with their memory, skills, journal, routines and watches; ${counted(shown.uploaded, ['uploaded skill', 'uploaded skills'])}; ${counted(shown.connectors, ['connector', 'connectors'])} without keys`
    : summary.isError
      ? 'Could not count what the file would hold.'
      : 'Counting what the file would hold.'

  return (
    <SettingsGroup
      label="Export"
      footnote="Never in the file: API keys, the vault, broker sessions, chat app pairings, passwords, or anything that looks like a key."
    >
      <SettingsItem
        title="Everything, as one file"
        status={{ tone: null, text: status }}
        control={
          <Button
            type="button"
            size="sm"
            className="shrink-0"
            onClick={() => save.mutate()}
            disabled={save.isPending || !shown}
          >
            {save.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
            Export
          </Button>
        }
      />
      <div className="flex items-start gap-2.5 px-4 py-3">
        <Checkbox
          id={checkboxId}
          checked={withChats}
          disabled={!shown || shown.chats.count === 0}
          onCheckedChange={(checked) => setWithChats(checked === true)}
          className="mt-0.5"
        />
        <label htmlFor={checkboxId} className="text-sm leading-5">
          Include the chats
          <span className="block text-xs text-muted-foreground">
            {shown
              ? chatsHint(shown.chats.count, shown.chats.messages, shown.chats.bytes)
              : 'Counting the chats.'}{' '}
            Whoever has the file can read them.
          </span>
        </label>
      </div>
      {save.error ? (
        <ErrorLine message={agentErrorMessage(save.error, 'Could not export')} />
      ) : null}
    </SettingsGroup>
  )
}

function ErrorLine({ message }: { message: string }) {
  return (
    <p role="alert" className="flex items-start gap-1.5 px-4 py-3 text-sm text-destructive">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <span>{message}</span>
    </p>
  )
}

function fileKey(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`
}

function ImportGroup({ onUpload }: { onUpload: (upload: TransferUpload, key: string) => void }) {
  const fileInput = useRef<HTMLInputElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const [folderError, setFolderError] = useState<string | null>(null)

  const onFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (file) onUpload({ kind: 'file', file }, fileKey(file))
  }
  const onFolder = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files ? Array.from(event.target.files) : []
    event.target.value = ''
    if (files.length === 0) return
    try {
      const upload = await folderUpload(files)
      setFolderError(null)
      onUpload(upload, files.map(fileKey).join('|'))
    } catch {
      setFolderError('The folder could not be read. Choose it again.')
    }
  }

  return (
    <SettingsGroup label="Import">
      <SettingsItem
        title="A file"
        status={{
          tone: null,
          text: "An OpenAlgo agent or bot file, a zip of Agent Skills, or another assistant's export. You read what it adds before anything is saved.",
        }}
        control={
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="shrink-0"
            onClick={() => fileInput.current?.click()}
          >
            Choose a file
          </Button>
        }
      />
      <SettingsItem
        title="A folder of Agent Skills"
        status={{
          tone: null,
          text: 'Each folder with a SKILL.md becomes an uploaded skill, off for every bot.',
        }}
        control={
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="shrink-0"
            onClick={() => folderInput.current?.click()}
          >
            Choose a folder
          </Button>
        }
      />
      <input
        ref={fileInput}
        type="file"
        accept={FILE_TYPES}
        className="hidden"
        aria-label="Agent file to import"
        onChange={onFile}
      />
      <input
        ref={folderInput}
        type="file"
        className="hidden"
        aria-label="Skills folder to import"
        {...FOLDER_PICKER}
        multiple
        onChange={(event) => void onFolder(event)}
      />
      {folderError ? <ErrorLine message={folderError} /> : null}
    </SettingsGroup>
  )
}

function AssistantGroup({ onUpload }: { onUpload: (upload: TransferUpload, key: string) => void }) {
  const replyId = useId()
  const [showPrompt, setShowPrompt] = useState(false)
  const [copied, setCopied] = useState<boolean | null>(null)
  const [reply, setReply] = useState('')
  const prompt = useQuery({
    queryKey: transferQueryKeys.prompt(),
    queryFn: getAssistantPrompt,
    staleTime: Number.POSITIVE_INFINITY,
  })

  const copy = async () => {
    if (prompt.data) setCopied(await copyText(prompt.data.prompt))
  }
  const read = () => {
    const file = new File([reply], 'assistant-reply.txt', { type: 'text/plain' })
    onUpload({ kind: 'file', file }, `reply:${reply.length}:${reply.slice(0, 64)}`)
  }

  return (
    <SettingsGroup
      label="From another assistant"
      footnote="The prompt asks for no keys or passwords, and a reply that carries one is refused."
    >
      <SettingsItem
        title="1. Ask it for its export"
        status={{
          tone: null,
          text:
            copied === true
              ? 'Copied. Paste it into the assistant you are moving from.'
              : copied === false
                ? 'The browser did not copy it. Open the prompt and copy it by hand.'
                : 'Copy this prompt into the assistant you are moving from. It answers with its memories, your instructions, its skills and routines.',
        }}
        action="Show prompt"
        open={showPrompt}
        onToggle={() => setShowPrompt((open) => !open)}
        control={
          <Button
            type="button"
            size="sm"
            className="shrink-0"
            onClick={() => void copy()}
            disabled={!prompt.data}
          >
            Copy prompt
          </Button>
        }
      >
        <Textarea
          readOnly
          aria-label="Prompt for the other assistant"
          value={prompt.data?.prompt ?? ''}
          className="h-64 font-mono text-xs"
        />
      </SettingsItem>
      <div className="space-y-2 px-4 py-3">
        <label htmlFor={replyId} className="text-sm">
          2. Paste its reply
          <span className="block text-xs text-muted-foreground">
            Paste all of it: words around the JSON, code fences and curly quotes are cleaned up. Or
            save the reply as a file and choose it under Import.
          </span>
        </label>
        <Textarea
          id={replyId}
          value={reply}
          onChange={(event) => setReply(event.target.value)}
          className="h-28 font-mono text-xs"
        />
        <div className="flex justify-end">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={read}
            disabled={reply.trim() === ''}
          >
            Read the reply
          </Button>
        </div>
      </div>
      {prompt.isError ? (
        <ErrorLine message={agentErrorMessage(prompt.error, 'Could not load the prompt')} />
      ) : null}
    </SettingsGroup>
  )
}

function ImportDialog({
  upload,
  onClose,
}: {
  upload: { value: TransferUpload; key: string } | null
  onClose: () => void
}) {
  const name = upload
    ? upload.value.kind === 'file'
      ? upload.value.file.name
      : upload.value.name
    : ''
  return (
    <Dialog
      open={upload !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Import</DialogTitle>
          <DialogDescription>{name}</DialogDescription>
        </DialogHeader>
        {upload ? (
          <TransferImport
            key={upload.key}
            upload={upload.value}
            uploadKey={upload.key}
            onCancel={onClose}
            onClose={onClose}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

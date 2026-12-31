// api/agentTransfer.ts
// Moving the agent: one file with every bot and what each learned, its import,
// and the prompt that asks another assistant for its own export. Routes under
// /agent/api/transfer; session authenticated and CSRF protected like the rest.

import type { Bot } from './agent'
import { webClient } from './client'

const TRANSFER_API = '/agent/api/transfer'

/** How many chats an export would carry, and about how large they are. */
export interface ChatTotals {
  count: number
  messages: number
  bytes: number
}

/** What an export of everything would hold, counted before it is made. */
export interface TransferSummary {
  bots: number
  uploaded: number
  connectors: number
  chats: ChatTotals
  /** Only when asked for one bot. */
  bot_chats?: ChatTotals
}

export async function getTransferSummary(bot?: number | 'builtin'): Promise<TransferSummary> {
  const response = await webClient.get<{ data: TransferSummary }>(`${TRANSFER_API}/summary`, {
    params: bot === undefined ? {} : { bot },
  })
  return response.data.data
}

/** What an export holds. With no `bot`, every bot, the uploaded skills, connectors and settings. */
export interface ExportScope {
  bot?: number | 'builtin'
  memory: boolean
  chats: boolean
}

export interface AgentFile {
  fileName: string
  blob: Blob
}

const EXPORT_FAILED = 'The file could not be made. Check your connection and try again.'

/** A download's refusal as its sentence: the body arrives as a Blob, so it is read here. */
async function exportRefusal(error: unknown): Promise<Error> {
  const data = (error as { response?: { data?: unknown } } | null)?.response?.data
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text()) as { message?: unknown }
      if (typeof parsed.message === 'string' && parsed.message.trim()) {
        return new Error(parsed.message)
      }
    } catch {
      return new Error(EXPORT_FAILED)
    }
  }
  return new Error(EXPORT_FAILED)
}

export async function exportAgent(scope: ExportScope): Promise<AgentFile> {
  const params: Record<string, string> = {
    memory: scope.memory ? '1' : '0',
    chats: scope.chats ? '1' : '0',
  }
  if (scope.bot !== undefined) params.bot = String(scope.bot)
  const response = await webClient
    .get<Blob>(`${TRANSFER_API}/export`, { params, responseType: 'blob' })
    .catch(async (error: unknown) => {
      throw await exportRefusal(error)
    })
  const named = /filename="?([^";]+)"?/.exec(String(response.headers['content-disposition'] ?? ''))
  return { fileName: named?.[1] ?? 'openalgo-agent.zip', blob: response.data }
}

/** Where a bot of the file goes: a new bot, the built-in bot, or a bot here by id. */
export type TransferTarget = 'new' | 'builtin' | number

export interface TransferChoices {
  /** By the bot's key in the file; one left out goes where the review first shows. */
  bots?: Record<string, TransferTarget>
  /**
   * By the bot's key in the file: write the file's job and instructions, as the
   * review shows them, into the bot it merges into. Without it a merge keeps
   * the bot's own and puts the file's in its memory archive.
   */
  take?: Record<string, boolean>
  /**
   * By the bot's key in the file: the file's notes, each as the review shows it
   * in `note_offers`, to write into the notes of the bot it merges into. The
   * others go to that bot's memory archive.
   */
  notes?: Record<string, string[]>
  /** By the connector's key in the file: give the new bots the trader's own connector. */
  connectors?: Record<string, boolean>
  /** Apply the file's settings that keep the agent as safe or safer. */
  settings?: boolean
}

/** One file, or the files of a chosen folder with their paths inside it. */
export type TransferUpload =
  | { kind: 'file'; file: File }
  | { kind: 'folder'; name: string; files: { path: string; text: string }[] }

/** A bot field a merge may take from the file. */
export type TransferTakeField = 'description' | 'instructions'

export type TransferCountKind = 'facts' | 'skills' | 'routines' | 'watches' | 'calls' | 'chats'

export interface TransferCount {
  added: number
  /** Already here, so not added again. */
  skipped: number
}

export interface TransferRename {
  what: string
  from: string
  to: string
}

export interface TransferBotReview {
  /** Its name in the file: `builtin` or `bot-<n>`. */
  key: string
  name: string
  builtin: boolean
  profile: {
    description: string | null
    instructions: string | null
    color: string | null
    face_color: Bot['face_color']
    shape: string | null
    toolkits: string[] | null
  }
  target: TransferTarget
  target_name: string
  targets: { value: TransferTarget; label: string }[]
  /** The file's job and instructions that differ from the bot's here. */
  offers: TransferTakeField[]
  /** What the merge writes: `offers` once the trader ticks them, else none. */
  fills: TransferTakeField[]
  /** For a merge, each of the file's notes the bot lacks, as it would be written. */
  note_offers: string[]
  /** The ones of `note_offers` ticked for its notes; the rest go to its archive. */
  note_takes: string[]
  /** The bot an earlier import of this same file put it into, if still here. */
  earlier: TransferTarget | null
  /** The file's switches, shown as data; an import never applies them. */
  switches: Record<string, unknown>
  counts: Record<TransferCountKind, TransferCount>
  archive_lines: number
  renamed: TransferRename[]
  notes: string[]
}

/** One of the trader's connectors a file's connector is; a new bot gets it only when ticked. */
export interface TransferConnectorOffer {
  /** The connector's key in the file. */
  key: string
  title: string
  host: string
  taken: boolean
}

export interface TransferSettingReview {
  key: string
  value: unknown
  here: unknown
  /** False when it is shown only; `reason` says why. */
  offered: boolean
  reason: string
}

export interface TransferReview {
  kind: 'openalgo' | 'bot_file' | 'assistant' | 'skills'
  label: string
  exported_at: string | null
  openalgo_version: string | null
  imported_before: boolean
  bots: TransferBotReview[]
  packs: { added: string[]; skipped: string[]; renamed: TransferRename[] }
  connectors: { added: string[]; offered: TransferConnectorOffer[] }
  settings: TransferSettingReview[]
  notes: string[]
  nothing_new: boolean
  /** Why these choices cannot be imported as they stand; choosing again clears it. */
  blocked: string | null
}

export interface TransferBotResult {
  key: string
  /** Null for the built-in bot. */
  bot_id: number | null
  name: string
  new: boolean
  counts: Record<TransferCountKind | 'archive', number>
  renamed: TransferRename[]
}

export interface TransferResult {
  label: string
  imported_on: string
  bots: TransferBotResult[]
  packs: string[]
  connectors: string[]
  settings: string[]
  notes: string[]
}

function sent(upload: TransferUpload, choices: TransferChoices) {
  const params: Record<string, string> = { choices: JSON.stringify(choices) }
  if (upload.kind === 'file') {
    params.file = upload.file.name
    return { params, body: upload.file as Blob }
  }
  params.folder = '1'
  params.file = upload.name
  return { params, body: JSON.stringify({ files: upload.files }) }
}

const RAW = { 'Content-Type': 'application/octet-stream' }

/** What importing the upload would add, merge and skip. Nothing is stored. */
export async function checkImport(
  upload: TransferUpload,
  choices: TransferChoices
): Promise<TransferReview> {
  const { params, body } = sent(upload, choices)
  const response = await webClient.post<{ data: TransferReview }>(`${TRANSFER_API}/check`, body, {
    params,
    headers: RAW,
  })
  return response.data.data
}

/** Import the upload with these choices, all in one go or not at all. */
export async function runImport(
  upload: TransferUpload,
  choices: TransferChoices
): Promise<TransferResult> {
  const { params, body } = sent(upload, choices)
  const response = await webClient.post<{ data: TransferResult }>(`${TRANSFER_API}/import`, body, {
    params,
    headers: RAW,
  })
  return response.data.data
}

export interface AssistantPrompt {
  prompt: string
  format: string
}

export async function getAssistantPrompt(): Promise<AssistantPrompt> {
  const response = await webClient.get<{ data: AssistantPrompt }>(`${TRANSFER_API}/prompt`)
  return response.data.data
}

/** Reads a chosen folder's files as text, each with its path inside the folder. */
export async function folderUpload(files: FileList | File[]): Promise<TransferUpload> {
  const listed = Array.from(files)
  const read = await Promise.all(
    listed.map(async (file) => ({
      path: file.webkitRelativePath || file.name,
      text: await file.text(),
    }))
  )
  const top = read[0]?.path.split('/')[0] ?? 'folder'
  return { kind: 'folder', name: top, files: read }
}

export const transferQueryKeys = {
  all: ['agent', 'transfer'] as const,
  summary: (bot?: number | 'builtin') =>
    [...transferQueryKeys.all, 'summary', bot ?? 'all'] as const,
  prompt: () => [...transferQueryKeys.all, 'prompt'] as const,
}

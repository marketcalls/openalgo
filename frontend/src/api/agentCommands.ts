import { type CommandLevel, isCommandLevel } from '@/lib/agent/commands'
import { agentQueryKeys } from './agent'
import { webClient } from './client'

const BASE = '/agent/api/commands'

/** A bot as the commands routes name it: its id, or `builtin` for the built-in bot. */
export type CommandBotRef = number | 'builtin'

export interface CommandLevelChoice {
  level: CommandLevel
  label: string
  /** What the level means for a command. */
  hint: string
  /** What the level means for every tool. */
  approval_hint: string
}

/** A bot's approval level and command settings, and what this computer lets a command reach. */
export interface CommandSettings {
  on: boolean
  /** The level its commands run at. */
  level: CommandLevel
  /** The level every other tool asks at. */
  approval_level: CommandLevel
  /** Both levels in words, as the chat composer shows them. */
  approval_label: string
  /** Saved before approval levels: everything but commands asks until a level is chosen. */
  set_before_levels: boolean
  /** How orders are approved at every level. */
  orders_kept: string
  folder: string
  /** The folder is the bot's own, under OpenAlgo's data folder. */
  own_folder: boolean
  default_folder: string
  levels: CommandLevelChoice[]
  /** What a command can reach on this computer, shown on the switch. */
  warning: string
  /** Where commands run here and what is hidden from them, one sentence each. */
  notes: string[]
  sandbox: string
  /** What the trader confirms before choosing Full access (in a container); null when nothing. */
  full_access_confirmation: string | null
}

export interface CommandSettingsChange {
  on?: boolean
  level?: CommandLevel
  /** A full path, or null for the bot's own folder. */
  folder?: string | null
  /** The trader confirmed `full_access_confirmation`, which the server requires to move to Full access. */
  full_access_confirmed?: true
}

/** One command saved with Always allow: it runs without asking, exactly as written. */
export interface SavedCommand {
  id: number
  engine: string
  folder: string
  command: string
  created_at: string
}

/** One command a bot ran, or was refused or denied. */
export interface CommandRun {
  id: number
  conversation_id: number | null
  engine: string
  command: string
  folder: string
  level: string
  approved_by: string | null
  outcome: string
  exit_code: number | null
  duration_ms: number | null
  started_at: string
}

type Raw = Record<string, unknown>

function record(value: unknown): Raw {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Raw) : {}
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function dataOf(body: unknown): unknown {
  return record(body).data
}

function readLevels(value: unknown): CommandLevelChoice[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const item = record(entry)
    return isCommandLevel(item.level)
      ? [
          {
            level: item.level,
            label: text(item.label),
            hint: text(item.hint),
            approval_hint: text(item.approval_hint),
          },
        ]
      : []
  })
}

export function readCommandSettings(value: unknown): CommandSettings {
  const raw = record(value)
  return {
    on: raw.on === true,
    level: isCommandLevel(raw.level) ? raw.level : 'ask',
    approval_level: isCommandLevel(raw.approval_level) ? raw.approval_level : 'ask',
    approval_label: text(raw.approval_label),
    set_before_levels: raw.set_before_levels === true,
    orders_kept: text(raw.orders_kept),
    folder: text(raw.folder),
    own_folder: raw.own_folder !== false,
    default_folder: text(raw.default_folder),
    levels: readLevels(raw.levels),
    warning: text(raw.warning),
    notes: Array.isArray(raw.notes)
      ? raw.notes.filter((note): note is string => typeof note === 'string')
      : [],
    sandbox: text(raw.sandbox),
    full_access_confirmation: confirmation(raw.full_access_confirmation),
  }
}

function confirmation(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function readSaved(value: unknown): SavedCommand | null {
  const raw = record(value)
  const id = numberOrNull(raw.id)
  if (id === null) return null
  return {
    id,
    engine: text(raw.engine),
    folder: text(raw.folder),
    command: text(raw.command),
    created_at: text(raw.created_at),
  }
}

function readRun(value: unknown): CommandRun | null {
  const raw = record(value)
  const id = numberOrNull(raw.id)
  if (id === null) return null
  return {
    id,
    conversation_id: numberOrNull(raw.conversation_id),
    engine: text(raw.engine),
    command: text(raw.command),
    folder: text(raw.folder),
    level: text(raw.level),
    approved_by: typeof raw.approved_by === 'string' ? raw.approved_by : null,
    outcome: text(raw.outcome),
    exit_code: numberOrNull(raw.exit_code),
    duration_ms: numberOrNull(raw.duration_ms),
    started_at: text(raw.started_at),
  }
}

function botPath(bot: CommandBotRef): string {
  return `${BASE}/bots/${encodeURIComponent(String(bot))}`
}

export async function getCommandSettings(bot: CommandBotRef): Promise<CommandSettings> {
  const response = await webClient.get(botPath(bot))
  return readCommandSettings(dataOf(response.data))
}

export async function putCommandSettings(
  bot: CommandBotRef,
  change: CommandSettingsChange
): Promise<CommandSettings> {
  const response = await webClient.put(botPath(bot), change)
  return readCommandSettings(dataOf(response.data))
}

export async function getSavedCommands(bot: CommandBotRef): Promise<SavedCommand[]> {
  const response = await webClient.get(`${botPath(bot)}/rules`)
  const rows = dataOf(response.data)
  return (Array.isArray(rows) ? rows : [])
    .map(readSaved)
    .filter((row): row is SavedCommand => row !== null)
}

export async function forgetSavedCommand(bot: CommandBotRef, id: number): Promise<void> {
  await webClient.delete(`${botPath(bot)}/rules/${id}`)
}

export async function getCommandRuns(bot: CommandBotRef): Promise<CommandRun[]> {
  const response = await webClient.get(`${botPath(bot)}/runs`)
  const rows = dataOf(response.data)
  return (Array.isArray(rows) ? rows : [])
    .map(readRun)
    .filter((row): row is CommandRun => row !== null)
}

/** A chat's own approval level, and its bot's that it follows when it has none. */
export interface ChatCommandLevel {
  /** The chat's own level; null follows its bot. */
  level: CommandLevel | null
  /** The level the chat runs at now, in words. */
  label: string
  command_level: CommandLevel | null
  bot_on: boolean
  bot_level: CommandLevel
  /** The bot's level in words. */
  bot_label: string
  /** What the trader confirms before choosing Full access for this chat; null when nothing. */
  full_access_confirmation: string | null
}

export async function getChatCommandLevel(conversationId: number): Promise<ChatCommandLevel> {
  const response = await webClient.get(`${BASE}/conversations/${conversationId}/level`)
  const raw = record(dataOf(response.data))
  return {
    level: isCommandLevel(raw.level) ? raw.level : null,
    label: text(raw.label),
    command_level: isCommandLevel(raw.command_level) ? raw.command_level : null,
    bot_on: raw.bot_on === true,
    bot_level: isCommandLevel(raw.bot_level) ? raw.bot_level : 'ask',
    bot_label: text(raw.bot_label),
    full_access_confirmation: confirmation(raw.full_access_confirmation),
  }
}

/** A chat's own approval level, null to follow its bot; `confirmed` sends the trader's confirmation of Full access, which a container requires. */
export async function putChatCommandLevel(
  conversationId: number,
  level: CommandLevel | null,
  confirmed = false
): Promise<void> {
  await webClient.put(
    `${BASE}/conversations/${conversationId}/level`,
    confirmed ? { level, full_access_confirmed: true } : { level }
  )
}

export const commandQueryKeys = {
  settings: (bot: CommandBotRef) => [...agentQueryKeys.all, 'commands', String(bot)] as const,
  saved: (bot: CommandBotRef) => [...agentQueryKeys.all, 'commands', String(bot), 'saved'] as const,
  runs: (bot: CommandBotRef) => [...agentQueryKeys.all, 'commands', String(bot), 'runs'] as const,
  chats: () => [...agentQueryKeys.all, 'commands', 'chat'] as const,
  chat: (conversationId: number) =>
    [...agentQueryKeys.all, 'commands', 'chat', conversationId] as const,
}

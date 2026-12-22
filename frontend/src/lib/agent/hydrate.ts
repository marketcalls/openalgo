/**
 * Turning a stored conversation back into the shape the thread renders.
 *
 * A reloaded conversation must look like the one that streamed, not like a
 * transcript of it. The backend records a turn with `_TurnRecorder` in
 * `blueprints/agent.py`, which puts the prose on `ag_message.content`, the tool
 * calls on `ag_message.tools`, and **everything else in one ordered sidecar on
 * `ag_message.notices`**, each entry keeping its own `type` discriminator:
 *
 * | stored entry | where it belongs on an AgentMessage |
 * | --- | --- |
 * | `{type: 'notice', level, message}` | one entry of `notices` |
 * | `{type: 'attachments', items}` | `attachments`, on the question that carried them |
 * | `{type: 'error', message, kind}` | one entry of `notices`, at error level |
 * | `{type: 'ui', content}` | one `openui` entry of `viz`, already accumulated |
 * | `{type: 'viz', kind, spec, title, source}` | one entry of `viz` |
 * | `{type: 'usage', ...}` | `usage` |
 * | `{type: 'confirm', run_id, session_id, requirements}` | `pending` |
 * | `{type: 'engine_request', ...}` | one entry of `engineRequests`, never live again |
 * | `{type: 'engine_request_resolved', ...}` | the outcome of that entry |
 * | `{type: 'report', routine, run_id, run_chat, at, question?}` | `report` |
 *
 * **Usage lives in that sidecar and nowhere else**, which is the whole reason
 * this file exists: read the row without unpacking it and a reloaded turn shows
 * no tokens and no cost, and the conversation total in the header silently
 * counts only what was sent since the page loaded.
 *
 * Three decisions that are not obvious:
 *
 * - **A stored chart renders after the prose, not inside it.** A live frame
 *   knows how much of the answer had been written when it arrived; the sidecar
 *   does not record that, and `_TurnRecorder` groups the viz entries together
 *   rather than interleaving them with the notices. Anchoring every stored
 *   chart at the end of the turn is the honest reading of what was kept, and
 *   guessing a position from the sidecar's order would put charts in places
 *   they were never drawn.
 * - **A stored confirmation is offered only while its request is open.** The
 *   server lists what still waits on the trader with the chat; a confirm entry
 *   whose run is not among them was decided, expired or ended at a restart.
 *   Re-offering Approve on it would let the operator answer a question that
 *   has been answered. Without that list, only the last message may offer one.
 * - **A report is outside text.** It is what a routine's run found, shown
 *   with its routine's name and time, and the bot reads it as such.
 * - **Every field is read defensively.** `ag_message.notices` is free-form JSON
 *   written by whatever frame vocabulary was live when the turn ran, so an
 *   older row can be missing a field a newer renderer reads. A missing token
 *   count is zero and a missing cost is unknown, never a crash in the middle of
 *   a conversation the operator wanted to re-read.
 */

import type {
  ChatMessage,
  CompactionBy,
  InboxItem,
  MessageNotice,
  NoticeLevel,
  ToolCall,
  UsageBilling,
} from '@/api/agent'
import type { AgentAttachmentMeta } from './attachments'
import { type AgentEngineRequest, readEngineRequest, withResolution } from './engineRequests'
import { failureOf } from './failedActions'
import { readMcpApp } from './mcpApps/app'
import { readMedia } from './media'
import { isMessageOrigin } from './openings'
import { type AgentQuestionSet, readQuestionSet } from './questions'
import { type AgentReport, readReport } from './reports'
import { writtenAt } from './timeStamps'
import {
  type AgentBackup,
  type AgentCompaction,
  type AgentMessage,
  type AgentNotice,
  type AgentPendingConfirm,
  type AgentUsage,
  compactionMessage,
  createAgentMessage,
} from './useAgentStream'
import { type AgentVizItem, OPENUI_VIZ, openUiSpec } from './viz'

/** The levels `Message.tsx` has a style for. Anything else is read as info. */
const NOTICE_LEVELS: readonly NoticeLevel[] = ['info', 'warning', 'error']

/**
 * A count that is safe to add up.
 *
 * @param value - Whatever the stored frame carried in that position.
 * @returns The number, or 0 when the row has none.
 */
function toCount(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

/**
 * A measurement that is allowed to be unknown.
 *
 * @param value - Whatever the stored frame carried in that position.
 * @returns The number, or null. Null is rendered as unknown, never as zero.
 */
function toMeasure(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function toText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function toLevel(value: unknown): NoticeLevel {
  return NOTICE_LEVELS.includes(value as NoticeLevel) ? (value as NoticeLevel) : 'info'
}

/**
 * Which billing path a stored turn took, when the row records one.
 *
 * Read strictly against the known values rather than passed through, so a
 * row carrying anything else falls back to unknown and the badge says what it
 * always said. Guessing `subscription` from an unrecognised value would tell an
 * operator a turn was covered by a plan when nobody said it was.
 *
 * @param value - Whatever the stored frame carried in that position.
 * @returns The billing path, or undefined when the row predates the field.
 */
function toBilling(value: unknown): UsageBilling | undefined {
  return value === 'subscription' || value === 'metered' || value === 'engine' ? value : undefined
}

/**
 * The stored usage frame as the badge reads it.
 *
 * `cost_usd` stays null when the row has no price, because the backend reports
 * null for a model absent from LiteLLM's price table and a rendered $0.00 would
 * make an expensive turn look free.
 *
 * **`billing` has to be carried here, or a reloaded turn silently loses it.**
 * This function rebuilds the usage field by field rather than spreading the
 * stored entry, so a field it does not name does not survive the round trip. A
 * turn that ran on a ChatGPT plan would come back looking like a turn on a
 * model nobody has priced, which is a different and less honest statement.
 *
 * @param entry - The `usage` entry from a message's notices sidecar.
 * @returns The turn's usage.
 */
function toUsage(entry: Extract<MessageNotice, { type: 'usage' }>): AgentUsage {
  const billing = toBilling(entry.billing)
  return {
    input_tokens: toCount(entry.input_tokens),
    output_tokens: toCount(entry.output_tokens),
    total_tokens: toCount(entry.total_tokens),
    cached_tokens: toCount(entry.cached_tokens),
    reasoning_tokens: toCount(entry.reasoning_tokens),
    cost_usd: toMeasure(entry.cost_usd),
    model: typeof entry.model === 'string' ? entry.model : null,
    ttft_ms: toMeasure(entry.ttft_ms),
    // Omitted rather than set to undefined when the row has none, so an older
    // message hydrates to exactly the object shape it did before this existed.
    ...(billing ? { billing } : {}),
    ...contextOf(entry),
  }
}

/** The context reading of a usage entry, or nothing for a row stored without one. */
function contextOf(
  entry: Pick<AgentUsage, 'context_tokens' | 'context_window'>
): Pick<AgentUsage, 'context_tokens' | 'context_window'> {
  const tokens = toMeasure(entry.context_tokens)
  if (tokens === null) return {}
  return { context_tokens: tokens, context_window: toMeasure(entry.context_window) }
}

const COMPACTED_BY: readonly CompactionBy[] = ['auto', 'manual', 'engine', 'fresh']

function toCompactedBy(value: unknown): CompactionBy {
  return COMPACTED_BY.find((by) => by === value) ?? 'auto'
}

/** A stored `compaction` row: a summary of the turns before it, OpenAlgo's or an engine's. */
export function hydrateCompaction(row: ChatMessage): AgentMessage {
  const meta = (row.notices ?? []).find((entry) => entry?.type === 'compaction')
  return {
    ...compactionMessage(row.id, toCompactedBy(meta?.by), toText(row.content)),
    at: writtenAt(row.created_at),
  }
}

/**
 * The tool calls of a stored turn, each already merged from its start and end.
 *
 * A call with no `ok` was still open when the turn ended, which is what the
 * timeline renders as unfinished rather than as failed.
 *
 * @param stored - The `tools` column, which is free-form JSON.
 * @returns One entry per call that carries an id.
 */
function toTools(stored: ChatMessage['tools']): ToolCall[] {
  if (!Array.isArray(stored)) return []
  const tools: ToolCall[] = []
  for (const entry of stored) {
    if (!entry) continue
    const media = readMedia(entry.media)
    const app = readMcpApp(entry.app)
    tools.push({
      id: toText(entry.id),
      name: toText(entry.name),
      args: entry.args ?? {},
      ok: typeof entry.ok === 'boolean' ? entry.ok : undefined,
      result: entry.result,
      duration: toMeasure(entry.duration),
      ...(entry.loaded === true ? { loaded: true } : {}),
      ...(entry.misnamed === true ? { misnamed: true } : {}),
      ...(entry.declined === true ? { declined: true } : {}),
      ...(entry.writes === true ? { writes: true } : {}),
      ...failureOf(entry),
      ...(media.length > 0 ? { media } : {}),
      ...(app ? { app } : {}),
      ...(typeof entry.at === 'number' && entry.at >= 0 ? { at: entry.at } : {}),
    })
  }
  return tools
}

/**
 * One stored row as a thread message.
 *
 * @param row - The message as `GET /agent/api/conversations/<id>` returned it.
 * @param offers - Whether a paused confirmation of this run may be offered
 *   again; see the module docstring.
 * @returns The message, in the same shape the live stream produces.
 */
function hydrateMessage(row: ChatMessage, offers: (runId: string) => boolean): AgentMessage {
  if (row.role === 'compaction') return hydrateCompaction(row)
  // 'system' and 'tool' are in the column's vocabulary but nothing writes them
  // today. Rendering an unexpected role as an assistant turn shows its content;
  // dropping it would lose the row without saying so.
  const role = row.role === 'user' ? 'user' : 'assistant'

  const content = toText(row.content)
  const notices: AgentNotice[] = []
  const attachments: AgentAttachmentMeta[] = []
  const viz: AgentVizItem[] = []
  let markup = ''
  let usage: AgentUsage | null = null
  let pending: AgentPendingConfirm | null = null
  let engineRequests: AgentEngineRequest[] = []
  let compaction: AgentCompaction | null = null
  let quickModel: string | null = null
  let backup: AgentBackup | null = null
  let report: AgentReport | null = null
  const questions: AgentQuestionSet[] = []

  for (const entry of row.notices ?? []) {
    if (!entry) continue
    switch (entry.type) {
      case 'notice':
        notices.push({ level: toLevel(entry.level), message: toText(entry.message) })
        break
      case 'attachments':
        // What the question carried. The bytes were never stored, so this
        // rebuilds the same labelled chips the composer showed and no image.
        for (const item of entry.items ?? []) {
          if (!item) continue
          attachments.push({
            name: toText(item.name),
            kind: item.kind === 'image' || item.kind === 'pdf' ? item.kind : 'text',
            mime: toText(item.mime),
            size: toCount(item.size),
          })
        }
        break
      case 'error':
        // The stream carries an error out of band; a stored one has nowhere
        // else to go, and losing it would leave a turn that stops mid-sentence
        // with no explanation of why.
        notices.push({ level: 'error', message: toText(entry.message) })
        break
      case 'ui':
        // A stored entry with a view id is a view of its own, in the order it
        // was drawn. One without is the single view an older server kept.
        if (entry.view) {
          viz.push({
            kind: OPENUI_VIZ,
            spec: openUiSpec(
              toText(entry.content),
              toText(entry.view),
              entry.state && typeof entry.state === 'object' && !Array.isArray(entry.state)
                ? entry.state
                : undefined,
              entry.pages
            ),
            title: '',
            source: '',
            at: content.length,
          })
        } else {
          markup += toText(entry.content)
        }
        break
      case 'viz':
        viz.push({
          kind: toText(entry.kind),
          spec:
            entry.spec && typeof entry.spec === 'object' && !Array.isArray(entry.spec)
              ? entry.spec
              : {},
          title: toText(entry.title),
          source: toText(entry.source),
          at: content.length,
        })
        break
      case 'usage':
        // A row holds at most one, and the last is the running total anyway.
        usage = toUsage(entry)
        break
      case 'confirm':
        pending = offers(toText(entry.run_id))
          ? {
              runId: toText(entry.run_id),
              sessionId: toText(entry.session_id),
              requirements: Array.isArray(entry.requirements) ? entry.requirements : [],
              level: entry.level || null,
            }
          : null
        break
      case 'report':
        report = readReport(entry)
        if (report?.question) questions.push(report.question)
        break
      case 'engine_request':
        engineRequests.push({
          request: readEngineRequest(entry),
          outcome: { status: 'ended' },
          at: content.length,
          vizBefore: viz.length,
        })
        break
      case 'engine_request_resolved':
        engineRequests = withResolution(engineRequests, entry)
        break
      case 'compaction':
        compaction = { by: toCompactedBy(entry.by), summary: '' }
        break
      case 'quick_model':
        quickModel = toText(entry.model) || null
        break
      case 'backup_model': {
        const model = toText(entry.model)
        backup = model ? { model, reason: toText(entry.reason) } : null
        break
      }
      case 'question': {
        const asked = readQuestionSet(entry)
        if (asked) questions.push(asked)
        break
      }
    }
  }

  if (markup) {
    // Last, so a turn that both drew a chart and composed markup keeps the
    // charts ahead of it, which is the order _TurnRecorder wrote them in.
    viz.push({
      kind: OPENUI_VIZ,
      spec: openUiSpec(markup),
      title: '',
      source: '',
      at: content.length,
    })
  }

  return createAgentMessage(role, content, {
    // Keyed on the row rather than on the hook's counter, so re-opening the
    // same conversation reuses React's nodes instead of remounting the thread.
    id: `stored-${row.id}`,
    tools: toTools(row.tools),
    attachments,
    notices,
    viz,
    usage,
    pending,
    engineRequests,
    compaction,
    quickModel,
    backup,
    questions,
    report,
    origin: isMessageOrigin(row.origin) ? row.origin : null,
    sentMidTurn: row.sent_mid_turn === true,
    streaming: false,
    runId: pending?.runId ?? null,
    sessionId: pending?.sessionId ?? null,
    at: writtenAt(row.created_at),
  })
}

/**
 * A stored conversation as the thread renders it.
 *
 * @param stored - The messages from `getConversation`, oldest first.
 * @param open - What still waits on the trader in the chat, as
 *   `getConversation` lists it. A paused run is offered again only while its
 *   approval is among them; without the list, only on the newest message.
 * @returns The same turns as thread messages, oldest first, each carrying its
 *   tools, its notices and its usage.
 */
export function hydrateMessages(
  stored: readonly ChatMessage[] | undefined,
  open?: readonly InboxItem[]
): AgentMessage[] {
  if (!Array.isArray(stored)) return []
  const last = stored.length - 1
  const waiting = new Set(
    (open ?? [])
      .filter((item) => item.kind === 'approval' && item.card.source !== 'engine')
      .map((item) => item.run_id)
  )
  return stored.map((row, index) =>
    hydrateMessage(row, (runId) => (open ? waiting.has(runId) : index === last))
  )
}

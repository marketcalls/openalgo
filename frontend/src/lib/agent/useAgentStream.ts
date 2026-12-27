/**
 * The hook that drives one agent conversation.
 *
 * It owns the message list, the run lifecycle and the accumulation of every
 * frame `stream.ts` delivers. A page supplies a composer and a renderer; this
 * supplies everything between them.
 *
 * **The one rule that matters most here: React state is not committed per
 * token.** Deltas are folded into a mutable draft held in a ref and the draft
 * is committed on an animation frame, so a burst of a hundred tokens produces
 * one render rather than a hundred. The reason is the renderer, not the hook: a
 * markdown parse of the accumulated answer on every token is quadratic in the
 * length of the answer, and a generated strategy is long. The final flush is
 * synchronous rather than scheduled, because an animation frame never fires in
 * a background tab and the tail of a turn must not wait for the tab to come
 * back.
 *
 * Two behaviours of the backend the hook is built around:
 *
 * - **A paused run ends its stream with a `confirm` frame and no `done`.** That
 *   is a decision waiting to be made, not a failure. The turn stops running,
 *   the message carries what is pending, and `confirm()` resumes it in place.
 * - **Aborting the fetch does not stop the run.** `stop()` aborts locally for
 *   an immediate stop to the UI, and posts the cancel route so the model stops
 *   being billed.
 * - **A chat answer outlives the page.** The server reads each chat turn to
 *   its end and stores it, so leaving a chat, or reloading, only stops
 *   following it. `rejoin()` follows it again, replayed from its first frame.
 *
 * Visualizations fold into **one ordered list**, `AgentMessage.viz`, whatever
 * engine draws them: a `viz` frame appends an item, and `ui` deltas accumulate
 * into the trailing OpenUI item. Each records the length of the prose when it
 * arrived, so the thread can put a chart back where the model drew it. Adding
 * a fourth renderer is a `kind` and a branch in `VizBlock`, and nothing here.
 */

import { useCallback, useEffect, useInsertionEffect, useRef, useState } from 'react'
import {
  type AgentSurface,
  type CompactionBy,
  type ConfirmRequirement,
  cancelRun,
  type MessageOrigin,
  type ReasoningEffort,
  type ToolCall,
} from '@/api/agent'
import {
  type AgentAttachment,
  type AgentAttachmentMeta,
  attachmentMeta,
  attachmentPayload,
} from './attachments'
import {
  type AgentEngineRequest,
  readEngineRequest,
  withPendingEnded,
  withResolution,
} from './engineRequests'
import { failureOf } from './failedActions'
import { putTurnStatus } from './liveStatus'
import { readMcpApp } from './mcpApps/app'
import { mergeMedia, readMedia } from './media'
import { proseAfterStep } from './proseAfterStep'
import { type AgentQuestionSet, readQuestionSet } from './questions'
import type { AgentReport } from './reports'
import {
  type AgentChartCommand,
  type AgentFrame,
  type AgentStreamPath,
  type CompactionFrame,
  type NoticeFrame,
  type SteeredFrame,
  streamAgentFrames,
  type UsageFrame,
} from './stream'
import {
  type AgentVizItem,
  OPENUI_VIZ,
  openUiMarkup,
  openUiSpec,
  openUiView,
  vizItemFromFrame,
} from './viz'

/** Fallback cadence where `requestAnimationFrame` is missing, in ms. */
const FRAME_MS = 16

const hasAnimationFrame = typeof requestAnimationFrame === 'function'

function requestFrame(callback: () => void): number {
  return hasAnimationFrame ? requestAnimationFrame(callback) : setTimeout(callback, FRAME_MS)
}

function cancelFrame(handle: number): void {
  if (hasAnimationFrame) cancelAnimationFrame(handle)
  else clearTimeout(handle)
}

// ---------------------------------------------------------------------------
// Shapes
// ---------------------------------------------------------------------------

/** `compaction` is the divider OpenAlgo's summary of earlier turns renders as. */
export type AgentRole = 'user' | 'assistant' | 'compaction'

/** The backup model that answered because the chat's engine could not, and why. */
export interface AgentBackup {
  model: string
  reason: string
}

/** Earlier turns condensed into a summary. */
export interface AgentCompaction {
  by: CompactionBy
  /** OpenAlgo's summary; empty when an engine condensed its own session. */
  summary: string
}

/**
 * Usage for one turn, in the wire's own field names.
 *
 * A reloaded conversation carries the same object in its notices sidecar, so
 * one renderer serves the live turn and the persisted one without an adapter
 * between them. `cost_usd` is null when the price is unknown; render it as
 * unknown, never as zero.
 */
export type AgentUsage = Omit<UsageFrame, 'type'>

export type AgentNotice = Omit<NoticeFrame, 'type'>

/** What a paused run is waiting on, carried by the message that paused. */
export interface AgentPendingConfirm {
  runId: string
  sessionId: string
  requirements: ConfirmRequirement[]
  /** The chat's approval level in words when the run paused; null when not sent. */
  level?: string | null
}

export interface AgentMessage {
  /** Stable across the whole turn, which is what keeps React keys honest. */
  id: string
  role: AgentRole
  content: string
  /** The reasoning trace, kept apart from the answer. */
  reasoning: string
  /**
   * Every visualization in this turn, in arrival order.
   *
   * One list holds all three renderers rather than a field per engine, because
   * each carries its own `kind` and each records the point in `content` it
   * arrived at, which is what lets the thread interleave charts with the prose
   * instead of stacking them all after it. OpenUI markup is one of them: `ui`
   * deltas accumulate into the trailing `openui` item, so a turn that draws,
   * writes, then draws again renders in that order.
   */
  viz: AgentVizItem[]
  /** In dispatch order. A call with no `ok` yet is still running. */
  tools: ToolCall[]
  /**
   * The files this question carried, on a user message.
   *
   * Metadata only, and that is what the server keeps too: a stored row records
   * a file's name, kind, type, size and digest and never its bytes. So the
   * thread shows that a file was sent and which one, and a reloaded
   * conversation shows exactly the same thing as the live one.
   */
  attachments: AgentAttachmentMeta[]
  notices: AgentNotice[]
  usage: AgentUsage | null
  /** Set when this turn paused for approval; null once it is decided. */
  pending: AgentPendingConfirm | null
  /** Every call an engine parked for the trader in this turn, in arrival order. */
  engineRequests: AgentEngineRequest[]
  /**
   * On a `compaction` message, the summary it shows. On an assistant message,
   * set when the engine condensed its own session during the turn.
   */
  compaction: AgentCompaction | null
  /** The quick model's name when it answered instead of the model chosen. */
  quickModel: string | null
  /** Set when the backup model answered because the chat's engine could not. */
  backup: AgentBackup | null
  /** What the model asked the trader with `ask_trader`, in the order it asked. */
  questions: AgentQuestionSet[]
  /** Set on a routine's report: the message is what its run found, not the bot's own reply. */
  report: AgentReport | null
  /** Who wrote a user message the trader did not type; null for the trader's own. */
  origin: MessageOrigin | null
  /** A user message the running answer took in while it worked. */
  sentMidTurn: boolean
  /** True while the turn is still streaming into this message. */
  streaming: boolean
  runId: string | null
  sessionId: string | null
  /** When it was written, in epoch milliseconds; null when a stored row did not say. */
  at: number | null
}

let messageSeq = 0

/**
 * Build a message.
 *
 * Exported so a page hydrating a stored conversation builds the same shape the
 * live stream produces, rather than a second one the renderer has to know
 * about.
 *
 * @param role - Who the message is from.
 * @param content - The prose, empty for an assistant turn about to stream.
 * @param overrides - Any field to set on top of the empty message.
 * @returns A message with a fresh id unless one is given in `overrides`.
 */
export function createAgentMessage(
  role: AgentRole,
  content = '',
  overrides: Partial<AgentMessage> = {}
): AgentMessage {
  messageSeq += 1
  return {
    id: `${role}-${messageSeq}`,
    role,
    content,
    reasoning: '',
    viz: [],
    tools: [],
    attachments: [],
    notices: [],
    usage: null,
    pending: null,
    engineRequests: [],
    compaction: null,
    quickModel: null,
    backup: null,
    questions: [],
    report: null,
    origin: null,
    sentMidTurn: false,
    streaming: false,
    runId: null,
    sessionId: null,
    at: Date.now(),
    ...overrides,
  }
}

/**
 * The divider for OpenAlgo's summary of earlier turns.
 *
 * @param id - The stored `compaction` row.
 */
export function compactionMessage(
  id: number | string,
  by: CompactionBy,
  summary: string
): AgentMessage {
  return createAgentMessage('compaction', summary, {
    id: `stored-${id}`,
    compaction: { by, summary },
  })
}

/**
 * Put a summary's divider before the newest question, where the summary was
 * written: after the turns it stands for and before the one it was first read
 * by. A divider already in the thread is left where it is.
 */
export function withCompaction(messages: AgentMessage[], divider: AgentMessage): AgentMessage[] {
  if (messages.some((message) => message.id === divider.id)) return messages
  let at = messages.length
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === 'user') {
      at = index
      break
    }
  }
  return [...messages.slice(0, at), divider, ...messages.slice(at)]
}

function onCompactionFrame(
  frame: CompactionFrame,
  draft: AgentMessage,
  setMessages: (update: (prev: AgentMessage[]) => AgentMessage[]) => void
): void {
  if (frame.message_id === '' || frame.message_id == null) {
    draft.compaction = { by: frame.by, summary: '' }
    return
  }
  const divider = compactionMessage(frame.message_id, frame.by, frame.summary ?? '')
  setMessages((prev) => withCompaction(prev, divider))
}

/** The most a running call's streamed output keeps: its latest characters. */
export const LIVE_OUTPUT_CHARS = 20_000

/** A running call's output with the next piece added, keeping its latest characters. */
export function liveOutput(sofar: unknown, piece: string): string {
  const joined = (typeof sofar === 'string' ? sofar : '') + piece
  return joined.length > LIVE_OUTPUT_CHARS ? joined.slice(-LIVE_OUTPUT_CHARS) : joined
}

function storedId(id: number | string | null | undefined): string | null {
  return id === '' || id == null ? null : `stored-${id}`
}

/**
 * Put what a message sent mid-answer split off ahead of the answer streaming
 * now. A page that rejoined already loaded them as stored rows; those stay as
 * they are.
 */
export function withSteer(
  messages: AgentMessage[],
  draftId: string,
  split: AgentMessage[]
): AgentMessage[] {
  const known = new Set(messages.map((message) => message.id))
  const fresh = split.filter((message) => !known.has(message.id))
  if (fresh.length === 0) return messages
  const at = messages.findIndex((message) => message.id === draftId)
  if (at < 0) return [...messages, ...fresh]
  return [...messages.slice(0, at), ...fresh, ...messages.slice(at)]
}

/** The answer so far, closed, or null when it showed nothing. */
function answerSoFar(draft: AgentMessage, frame: SteeredFrame): AgentMessage | null {
  const stored = storedId(frame.answer_id)
  const shown =
    draft.content.trim() !== '' ||
    draft.tools.length > 0 ||
    draft.viz.length > 0 ||
    draft.questions.length > 0
  if (!stored && !shown) return null
  return {
    ...draft,
    id: stored ?? createAgentMessage('assistant').id,
    tools: draft.tools.map((tool) => ({ ...tool })),
    notices: [...draft.notices],
    viz: draft.viz.map((item) => ({ ...item })),
    engineRequests: [...draft.engineRequests],
    questions: [...draft.questions],
    usage: null,
    pending: null,
    streaming: false,
  }
}

function onSteeredFrame(
  frame: SteeredFrame,
  draft: AgentMessage,
  setMessages: (update: (prev: AgentMessage[]) => AgentMessage[]) => void
): void {
  const answered = answerSoFar(draft, frame)
  const stored = storedId(frame.message_id)
  const question = createAgentMessage('user', frame.content, {
    ...(stored ? { id: stored } : {}),
    sentMidTurn: true,
  })
  const split = answered ? [answered, question] : [question]
  draft.at = Date.now()
  draft.content = ''
  draft.reasoning = ''
  draft.viz = []
  draft.tools = []
  draft.notices = []
  draft.engineRequests = []
  draft.questions = []
  draft.compaction = null
  setMessages((prev) => withSteer(prev, draft.id, split))
}

export interface UseAgentStreamOptions {
  /** Which surface the run belongs to. Decides which tools it is given. */
  surface?: AgentSurface
  /**
   * The conversation to continue. Read once, as the initial value; use
   * `setConversation` to switch afterwards, and leave it null to have the first
   * send open a new conversation in the same round trip.
   */
  conversationId?: number | null
  /** The model row to run. Omitted means the chat's own, its bot's, or the default. */
  modelId?: number | null
  /** The bot a new conversation opens under. Ignored once it has an id. */
  botId?: number | null
  reasoningEffort?: ReasoningEffort | null
  /**
   * Whether this session is asking for order tools. The backend ANDs this with
   * the operator's own setting, so asking is not the same as getting.
   */
  tradingEnabled?: boolean
  /**
   * The chart panel's context, read **fresh at send time** rather than captured
   * at mount, so the agent sees the chart as it currently is.
   */
  getChartContext?: () => Record<string, unknown> | null
  /** Applied by the `/trading` terminal. */
  onChartCommand?: (commands: AgentChartCommand[]) => void
  /** Every frame, before the hook folds it in, for a panel that needs the raw feed. */
  onFrame?: (frame: AgentFrame) => void
}

/**
 * What one turn carries besides its words.
 *
 * Both fields are optional on the wire and both default the way the backend
 * defaults them: no `attachments` key means none, and an absent `web_search`
 * means on. So a caller that has neither sends exactly the body it sent before
 * either existed.
 */
export interface AgentTurnOptions {
  /** Files to send with this message. The bytes travel; nothing is stored. */
  attachments?: readonly AgentAttachment[]
  /**
   * Run this one turn on a different surface from the hook's.
   *
   * The voice surface needs it: a spoken question and a typed one share this
   * hook, the same conversation and the same message list, but they do not want
   * the same tools or the same prompt - an answer meant for a speaker is two
   * sentences with no markdown in it. Passing the surface per turn is what lets
   * a spoken turn render as an ordinary message, with its tool timeline,
   * without the chat page having to run a second stream of its own.
   */
  surface?: AgentSurface
  /**
   * False withholds the web search tools from this turn.
   *
   * Only false is transmitted. `/chat/confirm` needs none of this: the server
   * recovers the switch from the stored row and ANDs it with whatever the body
   * sends, so approving a paused order cannot hand the resumed run a tool the
   * question withheld.
   */
  webSearch?: boolean
  /**
   * The message is a pick on a new bot's setup card: the chat opens marked as
   * the bot setting itself up. Sent only for a new chat.
   */
  setup?: boolean
}

export interface UseAgentStreamResult {
  messages: AgentMessage[]
  running: boolean
  conversationId: number | null
  error: string | null
  /** Send a message and stream the answer. Ignored while a turn is running. */
  send: (text: string, turn?: AgentTurnOptions) => Promise<void>
  /** Abort locally and cancel the run server side. */
  stop: () => Promise<void>
  /**
   * Follow the answer still running in the open conversation, replayed from
   * its first frame into a new assistant message. Resolves false, adding
   * nothing, when nothing runs there any more.
   */
  rejoin: () => Promise<boolean>
  /** Resume the paused run. Decisions are keyed by requirement or tool call id. */
  confirm: (decisions: Record<string, boolean>, note?: string) => Promise<void>
  /** Drop the conversation and start a new one on the next send. */
  reset: () => void
  /** Switch to another conversation, optionally with its stored messages. */
  setConversation: (id: number | null, messages?: AgentMessage[]) => void
  /** Add a summary's divider at the end of the thread, once. */
  appendCompaction: (divider: AgentMessage) => void
  /** Takes a divider out of the thread, as an undone fresh start. */
  removeCompaction: (id: string) => void
}

// ---------------------------------------------------------------------------
// The hook
// ---------------------------------------------------------------------------

export function useAgentStream(options: UseAgentStreamOptions = {}): UseAgentStreamResult {
  const [messages, setMessages] = useState<AgentMessage[]>([])
  const [running, setRunning] = useState(false)
  const [conversationId, setConversationId] = useState<number | null>(
    options.conversationId ?? null
  )
  const [error, setError] = useState<string | null>(null)

  // Everything the callbacks read goes through a ref, so they stay stable for
  // the lifetime of the hook and a re-render never tears down a live run.
  const optionsRef = useRef(options)
  const messagesRef = useRef(messages)
  const conversationIdRef = useRef(conversationId)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    optionsRef.current = options
    messagesRef.current = messages
    conversationIdRef.current = conversationId
  })

  const runningRef = useRef(false)
  const abortRef = useRef<AbortController | null>(null)

  // The streaming message, mutated in place. Nothing in React state points at
  // this object: `flushNow` commits a copy, so a render never observes a half
  // written message and memoized children still see a new identity per flush.
  const draftRef = useRef<AgentMessage | null>(null)
  const dirtyRef = useRef(false)
  const frameHandleRef = useRef<number | null>(null)

  /** Commit the draft now, cancelling any flush already scheduled. */
  const flushNow = useCallback(() => {
    if (frameHandleRef.current !== null) {
      cancelFrame(frameHandleRef.current)
      frameHandleRef.current = null
    }
    const draft = draftRef.current
    if (!draft || !dirtyRef.current) return
    dirtyRef.current = false
    const snapshot: AgentMessage = {
      ...draft,
      tools: draft.tools.map((tool) => ({ ...tool })),
      notices: [...draft.notices],
      // Each item is copied; its `spec` deliberately is not. A chart's spec
      // never changes, and `CandleViz` keys its whole chart lifecycle on that
      // object's identity, so cloning it here would tear the chart down and
      // rebuild it on every streamed token. Growing OpenUI markup is handled
      // the other way round: the `ui` case assigns a **new** spec object, so
      // the payload that did change carries a new identity anyway.
      viz: draft.viz.map((item) => ({ ...item })),
      engineRequests: [...draft.engineRequests],
    }
    setMessages((prev) => prev.map((item) => (item.id === snapshot.id ? snapshot : item)))
  }, [])

  /** Ask for a commit on the next animation frame, at most one per frame. */
  const scheduleFlush = useCallback(() => {
    dirtyRef.current = true
    if (frameHandleRef.current !== null) return
    frameHandleRef.current = requestFrame(() => {
      frameHandleRef.current = null
      flushNow()
    })
  }, [flushNow])

  const handleFrame = useCallback(
    (frame: AgentFrame) => {
      optionsRef.current.onFrame?.(frame)
      const draft = draftRef.current
      if (!draft) return

      switch (frame.type) {
        case 'start': {
          draft.runId = frame.run_id
          draft.sessionId = frame.session_id
          // A conversation is created by the first send, so this is where a new
          // one learns its id.
          const id = Number(frame.conversation_id)
          if (Number.isFinite(id) && id !== conversationIdRef.current) {
            conversationIdRef.current = id
            setConversationId(id)
          }
          // Re-key the question just sent to the row the server stored it as,
          // so it can be edited later. Local ids are counters like `user-3`,
          // and truncation names rows by database id; without this the newest
          // question is the one message that cannot be edited.
          //
          // It is committed straight to state rather than through the draft:
          // the draft is the ASSISTANT message being streamed, and the question
          // is already in the list above it.
          const storedUser = Number(frame.user_message_id)
          if (Number.isFinite(storedUser) && storedUser > 0) {
            setMessages((prev) => {
              // A page that rejoined has it stored already, and after a message
              // sent mid-answer it is no longer the newest question.
              if (prev.some((item) => item.id === `stored-${storedUser}`)) return prev
              // A plain reverse scan: findLastIndex needs a newer lib target
              // than this project sets, and one loop is not worth moving it.
              let index = -1
              for (let scan = prev.length - 1; scan >= 0; scan -= 1) {
                if (prev[scan].role === 'user') {
                  index = scan
                  break
                }
              }
              if (index < 0) return prev
              const next = [...prev]
              next[index] = { ...next[index], id: `stored-${storedUser}` }
              return next
            })
          }
          scheduleFlush()
          break
        }
        case 'token': {
          const step = draft.tools[draft.tools.length - 1]
          draft.content +=
            step?.at === draft.content.length
              ? proseAfterStep(draft.content, frame.delta)
              : frame.delta
          scheduleFlush()
          break
        }
        case 'reasoning':
          draft.reasoning += frame.delta
          scheduleFlush()
          break
        case 'ui': {
          const open = draft.viz[draft.viz.length - 1]
          if (frame.view) {
            draft.viz = [
              ...draft.viz,
              {
                kind: OPENUI_VIZ,
                spec: openUiSpec(frame.delta, frame.view, undefined, frame.pages),
                title: '',
                source: '',
                at: draft.content.length,
              },
            ]
          } else if (open && open.kind === OPENUI_VIZ && !openUiView(open.spec)) {
            open.spec = openUiSpec(openUiMarkup(open.spec) + frame.delta)
          } else {
            draft.viz = [
              ...draft.viz,
              {
                kind: OPENUI_VIZ,
                spec: openUiSpec(frame.delta),
                title: '',
                source: '',
                at: draft.content.length,
              },
            ]
          }
          scheduleFlush()
          break
        }
        case 'viz':
          // `at` is what puts the chart back where the model drew it. The
          // spec itself is never inspected here: an unknown kind is stored
          // and the renderer decides it can draw nothing, which is what lets
          // a newer backend add a kind without a client release.
          draft.viz = [...draft.viz, vizItemFromFrame(frame, draft.content.length)]
          scheduleFlush()
          break
        case 'tool_start':
          draft.tools = [
            ...draft.tools,
            {
              id: frame.id,
              name: frame.name,
              args: frame.args ?? {},
              at: draft.content.length,
              ...(frame.writes === true ? { writes: true } : {}),
            },
          ]
          scheduleFlush()
          break
        case 'tool_output': {
          const running = draft.tools.find((tool) => tool.id === frame.id)
          if (running && running.ok === undefined) {
            running.result = liveOutput(running.result, frame.text)
            scheduleFlush()
          }
          break
        }
        case 'tool_end': {
          // Matched by call id, never by name or position: one turn can run the
          // same tool more than once and the results come back interleaved.
          const started = draft.tools.find((tool) => tool.id === frame.id)
          if (started) {
            started.ok = frame.ok
            started.result = frame.result
            started.duration = frame.duration
            if (frame.loaded) started.loaded = true
            if (frame.misnamed) started.misnamed = true
            if (frame.declined) started.declined = true
            Object.assign(started, failureOf(frame))
          } else {
            draft.tools = [
              ...draft.tools,
              {
                id: frame.id,
                name: frame.name,
                ok: frame.ok,
                result: frame.result,
                duration: frame.duration,
                ...(frame.loaded ? { loaded: true } : {}),
                ...(frame.misnamed ? { misnamed: true } : {}),
                ...(frame.declined ? { declined: true } : {}),
                ...failureOf(frame),
              },
            ]
          }
          scheduleFlush()
          break
        }
        case 'media': {
          // Matched by call id like `tool_end`; a frame for a call this turn
          // did not make shows nothing, as it is not stored either.
          const call = draft.tools.find((tool) => tool.id === frame.tool_id)
          if (call) {
            call.media = mergeMedia(call.media ?? [], readMedia(frame.items))
            scheduleFlush()
          }
          break
        }
        case 'mcp_app': {
          const call = draft.tools.find((tool) => tool.id === frame.tool_id)
          const app = readMcpApp(frame)
          if (call && app && !call.app) {
            call.app = app
            scheduleFlush()
          }
          break
        }
        case 'chart_command':
          optionsRef.current.onChartCommand?.(frame.commands ?? [])
          break
        case 'confirm':
          // The stream ends here with no done frame. Not a failure: the run is
          // parked until the operator decides.
          draft.pending = {
            runId: frame.run_id,
            sessionId: frame.session_id,
            requirements: frame.requirements ?? [],
            level: frame.level ?? null,
          }
          draft.streaming = false
          scheduleFlush()
          break
        case 'engine_request':
          draft.engineRequests = [
            ...draft.engineRequests,
            {
              request: readEngineRequest(frame),
              outcome: { status: 'pending' },
              at: draft.content.length,
              vizBefore: draft.viz.length,
            },
          ]
          scheduleFlush()
          break
        case 'engine_request_resolved':
          draft.engineRequests = withResolution(draft.engineRequests, frame)
          scheduleFlush()
          break
        case 'notice':
          draft.notices = [...draft.notices, { level: frame.level, message: frame.message }]
          scheduleFlush()
          break
        case 'status':
          // Kept off the message list, so a frame re-renders only the line that shows it.
          putTurnStatus(draft.id, { phrase: frame.phrase, step: frame.step })
          break
        case 'compaction':
          onCompactionFrame(frame, draft, setMessages)
          scheduleFlush()
          break
        case 'quick_model':
          draft.quickModel = frame.model
          scheduleFlush()
          break
        case 'backup_model':
          draft.backup = { model: frame.model, reason: frame.reason }
          scheduleFlush()
          break
        case 'question': {
          const asked = readQuestionSet(frame)
          if (asked) {
            draft.questions = [...draft.questions, asked]
            scheduleFlush()
          }
          break
        }
        case 'steered':
          onSteeredFrame(frame, draft, setMessages)
          scheduleFlush()
          break
        case 'usage':
          // Each usage frame is the running total for the turn, so the newest
          // replaces the last rather than adding to it. cost_usd stays null
          // when the model has no price: the UI must show that as unknown.
          draft.usage = {
            input_tokens: frame.input_tokens,
            output_tokens: frame.output_tokens,
            total_tokens: frame.total_tokens,
            cached_tokens: frame.cached_tokens,
            reasoning_tokens: frame.reasoning_tokens,
            cost_usd: frame.cost_usd,
            model: frame.model,
            ttft_ms: frame.ttft_ms,
            // Without it a plan or engine turn reads as unpriced until a reload.
            ...(frame.billing ? { billing: frame.billing } : {}),
            ...(typeof frame.context_tokens === 'number'
              ? {
                  context_tokens: frame.context_tokens,
                  context_window: frame.context_window ?? null,
                }
              : {}),
          }
          scheduleFlush()
          break
        case 'error':
          setError(frame.message)
          draft.streaming = false
          scheduleFlush()
          break
        case 'done':
          draft.streaming = false
          scheduleFlush()
          break
      }
    },
    [scheduleFlush]
  )

  /**
   * Open an assistant message, stream one turn into it and close it.
   *
   * @param path - Which streaming route to post to.
   * @param body - The request body for that route.
   * @param prelude - Messages to append ahead of the assistant one, which is
   *   the user's message on a send and nothing on a resume.
   * @param dropIfSilent - Take the assistant message out again when the stream
   *   delivered no frame at all.
   * @returns Whether the stream delivered any frame.
   */
  const runTurn = useCallback(
    async (
      path: AgentStreamPath,
      body: Record<string, unknown>,
      prelude: AgentMessage[],
      dropIfSilent = false
    ): Promise<boolean> => {
      const draft = createAgentMessage('assistant', '', { streaming: true })
      draftRef.current = draft
      dirtyRef.current = false

      // The empty assistant message goes in with the user's, in one commit.
      // That empty bubble is what renders the thinking state.
      setMessages((prev) => [...prev, ...prelude, { ...draft }])

      const controller = new AbortController()
      abortRef.current = controller
      runningRef.current = true
      setRunning(true)

      let delivered = false
      const onFrame = (frame: AgentFrame) => {
        delivered = true
        handleFrame(frame)
      }
      try {
        await streamAgentFrames({ path, body, signal: controller.signal, onFrame })
      } catch (cause) {
        // A stream failure arrives as an error frame, so anything thrown here
        // came out of a frame handler and is a client side bug worth showing.
        setError(cause instanceof Error ? cause.message : 'The agent stream failed')
      } finally {
        draft.streaming = false
        putTurnStatus(draft.id, null)
        draft.engineRequests = withPendingEnded(draft.engineRequests)
        // A run discarded for another conversation no longer owns the refs:
        // the run that conversation started may already be using them.
        if (draftRef.current === draft) {
          dirtyRef.current = true
          // Synchronous, not scheduled: an animation frame does not fire in a
          // background tab, and the tail of the answer must not wait for one.
          flushNow()
          if (dropIfSilent && !delivered) {
            setMessages((prev) => prev.filter((item) => item.id !== draft.id))
          }
          draftRef.current = null
          abortRef.current = null
          runningRef.current = false
          setRunning(false)
        }
      }
      return delivered
    },
    [flushNow, handleFrame]
  )

  const send = useCallback(
    async (text: string, turn: AgentTurnOptions = {}) => {
      const message = text.trim()
      if (!message || runningRef.current) return
      setError(null)

      const {
        surface: hookSurface = 'chat',
        modelId,
        botId,
        reasoningEffort,
        tradingEnabled,
        getChartContext,
      } = optionsRef.current
      const surface = turn.surface ?? hookSurface
      const chartContext = getChartContext?.() ?? null

      const body: Record<string, unknown> = {
        message,
        surface,
        // Null opens a new conversation; the start frame carries its id back.
        conversation_id: conversationIdRef.current,
        trading_enabled: Boolean(tradingEnabled),
      }
      if (modelId != null) body.model_id = modelId
      if (botId != null && conversationIdRef.current === null) body.bot_id = botId
      if (reasoningEffort) body.reasoning_effort = reasoningEffort
      if (chartContext) body.chart_context = chartContext

      const files = turn.attachments ?? []
      if (files.length > 0) body.attachments = files.map(attachmentPayload)
      // Only the off case is sent. Absent means on, which is the default the
      // backend already had, so a caller that never touches the switch sends
      // the body it always sent.
      if (turn.webSearch === false) body.web_search = false
      if (turn.setup && conversationIdRef.current === null) body.setup = true

      await runTurn('/chat/stream', body, [
        createAgentMessage('user', message, { attachments: files.map(attachmentMeta) }),
      ])
    },
    [runTurn]
  )

  const confirm = useCallback(
    async (decisions: Record<string, boolean>, note?: string) => {
      if (runningRef.current) return
      const paused = [...messagesRef.current].reverse().find((item) => item.pending !== null)
      const pending = paused?.pending
      const conversation = conversationIdRef.current
      if (!paused || !pending || conversation === null) return

      setError(null)
      // The decision has been made, so the prompt comes off the message before
      // the resumed run starts writing to a new one.
      setMessages((prev) =>
        prev.map((item) => (item.id === paused.id ? { ...item, pending: null } : item))
      )

      const { surface = 'chat', modelId, tradingEnabled } = optionsRef.current
      const body: Record<string, unknown> = {
        run_id: pending.runId,
        session_id: pending.sessionId,
        conversation_id: conversation,
        decisions,
        surface,
        trading_enabled: Boolean(tradingEnabled),
      }
      if (modelId != null) body.model_id = modelId
      if (note) body.note = note

      await runTurn('/chat/confirm', body, [])
    },
    [runTurn]
  )

  const stop = useCallback(async () => {
    const runId = draftRef.current?.runId ?? null
    abortRef.current?.abort()
    if (!runId) return
    try {
      await cancelRun(runId)
    } catch {
      // Best effort, and deliberately silent: an error about a turn the
      // operator has already stopped is noise on top of what they asked for.
    }
  }, [])

  const rejoin = useCallback(async () => {
    const id = conversationIdRef.current
    if (id === null || runningRef.current) return false
    setError(null)
    return runTurn(`/conversations/${id}/live`, { after: 0 }, [], true)
  }, [runTurn])

  /** Stop following the live run without touching the server. */
  const discardRun = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    draftRef.current = null
    dirtyRef.current = false
    runningRef.current = false
    setRunning(false)
    if (frameHandleRef.current !== null) {
      cancelFrame(frameHandleRef.current)
      frameHandleRef.current = null
    }
  }, [])

  const reset = useCallback(() => {
    discardRun()
    conversationIdRef.current = null
    setConversationId(null)
    setMessages([])
    setError(null)
  }, [discardRun])

  const setConversation = useCallback(
    (id: number | null, next: AgentMessage[] = []) => {
      discardRun()
      conversationIdRef.current = id
      setConversationId(id)
      setMessages(next)
      setError(null)
    },
    [discardRun]
  )

  const appendCompaction = useCallback((divider: AgentMessage) => {
    setMessages((prev) => (prev.some((item) => item.id === divider.id) ? prev : [...prev, divider]))
  }, [])

  const removeCompaction = useCallback((id: string) => {
    setMessages((prev) => prev.filter((item) => item.id !== id || item.role !== 'compaction'))
  }, [])

  // Stop following on unmount. No cancel is posted: a chat answer goes on and
  // is stored for the next visit, and the server stops any other surface's
  // run once nobody follows it.
  useEffect(
    () => () => {
      abortRef.current?.abort()
      if (frameHandleRef.current !== null) cancelFrame(frameHandleRef.current)
    },
    []
  )

  return {
    messages,
    running,
    conversationId,
    error,
    send,
    stop,
    rejoin,
    confirm,
    reset,
    setConversation,
    appendCompaction,
    removeCompaction,
  }
}

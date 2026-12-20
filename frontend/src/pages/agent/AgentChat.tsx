/**
 * The agent conversation view.
 *
 * A scrolling thread with the composer pinned under it, the model picker and
 * the conversation's running cost in the header.
 *
 * Four behaviours are worth stating because the obvious implementations of
 * them are wrong:
 *
 * - **Auto-scroll fires on a new turn, not on a new token**, which is
 *   `usePinNewestQuestion`, shared with the chart panel. The trailing spacer
 *   below the thread is this page's half of that bargain: it is what lets the
 *   last question reach the top even when the answer is one line.
 *
 * - **Stop is a server-side action.** `stop()` aborts the fetch for an
 *   immediate end in the browser and posts the cancel route, because a run that
 *   is merely unwatched is still running and still being billed.
 *
 * - **The height comes from the viewport, not from a `calc()`.** The page sits
 *   under `FullWidthLayout`, which is an `h-screen` flex column with
 *   `overflow-hidden`, so this view is one `flex-1 min-h-0` row and every
 *   region inside it either shrinks to its content or takes the remainder.
 *   Exactly one element scrolls, the thread. A `min-height` guess drifts the
 *   moment the header or the composer changes height, and the composer walking
 *   off the bottom of a phone is how that drift shows up.
 *
 * - **The header total is the conversation's, not the session's.** A thread
 *   opened from the sidebar arrives with each stored turn's usage already on
 *   it, so the same sum covers turns typed an hour ago and turns typed a minute
 *   ago. A total that only counted what streamed since the page loaded would
 *   quietly report a long conversation as cheap.
 *
 * Full width is for the chrome, not for the prose. The header spans the
 * viewport and the conversation column does not: a 2000px line length is
 * unreadable, so messages and the composer share one capped, centred column
 * while the sidebar and the header bar use the space around it.
 *
 * The turn's model is resolved before the first stream byte, so switching the
 * picker mid-conversation applies to the next turn and never disturbs the one
 * in flight.
 *
 * Every chat belongs to a bot, and follows the bot's model until the picker
 * gives it one of its own, which the server keeps on the chat. The open chat
 * is in the address, `/agent/c/<id>`, so a reload or a link opens it again; a
 * new chat is `/agent`, or `/agent?bot=<id>` with a bot, until its first answer
 * gives it an id.
 *
 * A conversation runs on one engine, or on API models, for its whole life. The
 * engine comes from the stored row when a conversation is opened, and from the
 * turn's own model once the server accepts the first engine turn of a new one.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, SlidersHorizontal, X } from 'lucide-react'
import {
  Fragment,
  useCallback,
  useEffect,
  useEffectEvent,
  useInsertionEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import {
  agentErrorMessage,
  agentQueryKeys,
  type Bot,
  type BotListing,
  BUILTIN_REF,
  type Conversation,
  type ConversationDetail,
  createBot,
  getConversation,
  getSettings,
  getVoiceConfig,
  listBots,
  type ReasoningEffort,
  recordVoiceTranscript,
  setConversationModel,
  truncateConversation,
} from '@/api/agent'
import { ArchiveBotDialog } from '@/components/agent/ArchiveBotDialog'
import { BotAvatar } from '@/components/agent/BotAvatar'
import { BotSidePanel } from '@/components/agent/bot-panel/BotSidePanel'
import { CreateBotDialog } from '@/components/agent/bot-panel/CreateBotDialog'
import { ChatCommandLevel } from '@/components/agent/ChatCommandLevel'
import { CheckBacks } from '@/components/agent/CheckBacks'
import { Composer, type ComposerTurn } from '@/components/agent/Composer'
import { ContextRing } from '@/components/agent/ContextRing'
import { ConversationSidebar } from '@/components/agent/ConversationSidebar'
import { DeleteBotDialog } from '@/components/agent/DeleteBotDialog'
import { ExportBotDialog } from '@/components/agent/ExportBotDialog'
import { ImportBotDialog } from '@/components/agent/ImportBotDialog'
import { MemoryPanel } from '@/components/agent/MemoryPanel'
import { Message } from '@/components/agent/Message'
import { TimeStampLine } from '@/components/agent/MessageTime'
import { ModelPicker } from '@/components/agent/ModelPicker'
import { UsedInSession } from '@/components/agent/mcpApps/UsedInSession'
import { QueuedMessages } from '@/components/agent/QueuedMessages'
import { SetupCard } from '@/components/agent/SetupCard'
import { ConversationUsageBadge, sumUsage } from '@/components/agent/UsageBadge'
import { VoiceButton } from '@/components/agent/VoiceButton'
import { Watches } from '@/components/agent/Watches'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { useIsMobile } from '@/hooks/use-mobile'
import { freshName } from '@/lib/agent/botNames'
import { botOf, builtinOf } from '@/lib/agent/builtinBot'
import { useCheckBacks } from '@/lib/agent/checkBacks'
import { prefillComposer } from '@/lib/agent/composer'
import { conversationPin, holdsTurns } from '@/lib/agent/engines'
import type { FollowUp } from '@/lib/agent/followUp'
import { hydrateMessages } from '@/lib/agent/hydrate'
import { freeColor } from '@/lib/agent/mascot/palette'
import { useTurnBeat } from '@/lib/agent/mascot/useTurnBeat'
import type { MemoryBot } from '@/lib/agent/memory'
import { type PanelView, viewForSettings } from '@/lib/agent/panelPages'
import { useReportChannels } from '@/lib/agent/routines'
import { offersSetup } from '@/lib/agent/setup'
import { useAnsweredElsewhere } from '@/lib/agent/storedThread'
import { useStampedIds } from '@/lib/agent/timeStamps'
import { type AgentMessage, useAgentStream } from '@/lib/agent/useAgentStream'
import { undoableFreshStart, useContextControls } from '@/lib/agent/useContextControls'
import { useFollowUps, useNextTurns } from '@/lib/agent/useFollowUps'
import { useLastPick } from '@/lib/agent/useModelChoice'
import { useModelWindow } from '@/lib/agent/useModelWindow'
import { useThreadEngine } from '@/lib/agent/useThreadEngine'
import { useFocusMessage, usePinNewestQuestion } from '@/lib/agent/useThreadScroll'
import { ViewHostContext } from '@/lib/agent/viewScope'
import type { VoiceController, VoiceTranscriptLine } from '@/lib/agent/voice'
import { useWatches } from '@/lib/agent/watches'
import { cn } from '@/lib/utils'

/**
 * The reading column shared by the thread and the composer.
 *
 * They must be the same width or the box you type into stops lining up with
 * the answers it produces. 880 rather than 768, so approval JSON, tables and
 * cards have room on a wide screen while prose keeps a reading measure.
 */

const COLUMN = 'mx-auto w-full max-w-[55rem]'

/**
 * The surfaces this page serves, and therefore lists.
 *
 * A spoken question and a typed one land in the same thread list, so listing
 * only `chat` here hid every voice session an operator had ever had - including
 * the ones that never reached the agent at all.
 */
const AGENT_SURFACES = ['chat', 'voice'] as const

const NO_BOTS: readonly Bot[] = []

/** A whole number from the address, or null for anything else. */
function idFrom(value: string | null | undefined): number | null {
  return value != null && /^\d+$/.test(value) ? Number(value) : null
}

/**
 * The bot's direct reply to the question the trader typed last, the only answer
 * a retry may replace. A retry deletes everything after that question, so it is
 * offered only while that reply is the newest message: never under a routine's
 * report, nor under an answer nobody asked for, as a check-back's.
 */
function retryableReply(messages: readonly AgentMessage[]): string | null {
  const reply = messages.at(-1)
  const asked = messages.at(-2)
  if (reply?.role !== 'assistant' || reply.report) return null
  if (asked?.role !== 'user' || asked.origin) return null
  return reply.id
}

function chatPath(botId: number | null): string {
  return botId === null ? '/agent' : `/agent?bot=${botId}`
}

export default function AgentChat() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const routeId = idFrom(useParams().conversationId)
  const [searchParams, setSearchParams] = useSearchParams()
  const routeBot = idFrom(searchParams.get('bot'))
  const routeSettings = searchParams.get('settings')
  /** The bot of the chat on screen, or of the new chat about to open; null is the built-in bot. */
  const [botId, setBotId] = useState<number | null>(routeBot)
  /** The chat's own model, or the one picked for a new chat; null follows its bot. */
  const [chatModel, setChatModel] = useState<number | null>(null)
  /** True until a new chat's first turn; an opened chat never follows the last pick. */
  const [followsLastPick, setFollowsLastPick] = useState(true)
  /** Whether the opened chat had a turn when it was read, counting messages older than those shown. */
  const [hadTurns, setHadTurns] = useState(false)
  const [panel, setPanel] = useState<({ botId: number | null } & PanelView) | null>(null)
  const [memoryOf, setMemoryOf] = useState<MemoryBot | null>(null)
  const [creatingBot, setCreatingBot] = useState(false)
  const [exportOf, setExportOf] = useState<MemoryBot | null>(null)
  const [importing, setImporting] = useState<File | null>(null)
  const [deletingBot, setDeletingBot] = useState<Bot | null>(null)
  const [archivingBot, setArchivingBot] = useState<Bot | null>(null)
  const [modelError, setModelError] = useState<string | null>(null)
  const [routeError, setRouteError] = useState<string | null>(null)
  // Per turn, not persisted: effort belongs to the question being asked. The
  // bot's own effort applies while this stays on the default.
  const [effort, setEffort] = useState<ReasoningEffort>('off')
  const [editError, setEditError] = useState<string | null>(null)

  const botListing = useQuery({
    queryKey: agentQueryKeys.bots(),
    queryFn: listBots,
    staleTime: 30_000,
  })
  const builtin = builtinOf(botListing.data)
  const bot = botOf(botListing.data, botId)
  /** The bot drawn for the chat: the built-in bot while a deleted bot's chat is on screen. */
  const drawn = bot ?? builtin
  const botName = drawn.name
  const [lastPick, rememberPick] = useLastPick(
    botListing.data === undefined ? undefined : (bot?.model_id ?? null)
  )
  const pick = followsLastPick ? lastPick : null
  /** The model the next turn runs on: null is the configured default. */
  const modelId = chatModel ?? bot?.model_id ?? pick

  // The trading switch lives on the config page; the chat only reads it.
  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
    staleTime: 30_000,
  })
  const {
    kind: threadEngine,
    title: threadEngineTitle,
    setKind: setThreadEngine,
    noteTurnStarted,
  } = useThreadEngine(modelId)

  const {
    messages,
    running,
    error,
    conversationId,
    send: sendTurn,
    stop,
    rejoin,
    confirm,
    reset,
    setConversation,
    appendCompaction,
    removeCompaction,
  } = useAgentStream({
    surface: 'chat',
    // Null follows the chat's bot, which the server resolves; the last pick is
    // sent only when neither the bot nor the default names a model.
    modelId: chatModel ?? pick,
    botId,
    reasoningEffort: effort === 'off' ? null : effort,
    // Asking is not the same as getting: the backend ANDs this with the
    // operator's own trading setting, so a session that asks while trading is
    // off still receives no order tools. Reading it from settings is what
    // makes the config switch actually reach a turn; before this the flag was
    // never set and the order tools could not be offered at all, so an order
    // request came back as a refusal rather than an approval prompt.
    tradingEnabled: settings.data?.data.trading_enabled ?? false,
    // Watched only while a spoken turn is running. The frames still drive the
    // message list the ordinary way; this reads two things off the side of
    // them - the words to speak, and the fact that a tool is taking a while.
    onFrame: (frame) => {
      if (frame.type === 'start') noteTurnStarted()
      if (!spokenAnswer.current) return
      if (frame.type === 'token') spokenAnswer.current.text += frame.delta
      else if (frame.type === 'tool_start') voiceController.current?.sayWorking(frame.name)
      else if (frame.type === 'confirm') {
        // A spoken turn paused for approval. The card renders as it always
        // does; this additionally lets the trader answer it out loud, with
        // the server deciding whether what they said was the phrase.
        const runId = frame.run_id
        const ids = frame.requirements.map((requirement) => requirement.id)
        voiceController.current?.awaitApproval(runId, () => {
          void confirm(Object.fromEntries(ids.map((id) => [id, true])))
        })
        spokenAnswer.current.text ||= awaitingApprovalLine.current
      }
    },
  })

  /** Sends a turn; a new chat's first one makes the last pick the chat's own model. */
  const send = useCallback(
    (...turn: Parameters<typeof sendTurn>) => {
      if (followsLastPick) {
        setFollowsLastPick(false)
        if (chatModel === null) setChatModel(lastPick)
      }
      return sendTurn(...turn)
    },
    [chatModel, followsLastPick, lastPick, sendTurn]
  )

  /**
   * Where a spoken turn's answer is collected while it streams.
   *
   * Null except while one is running, which is also what keeps `onFrame` free
   * for typed turns. Read after the send resolves rather than from `messages`,
   * because React state has not necessarily flushed by then and the words are
   * wanted the instant the turn ends.
   */
  const spokenAnswer = useRef<{ text: string } | null>(null)
  const voiceController = useRef<VoiceController | null>(null)

  /**
   * Every line of the spoken conversation, in order.
   *
   * Kept beside `messages` rather than folded into them because they are
   * different records: a message is what the agent decided, a line is what was
   * said out loud, and a speech model paraphrases the one into the other. Both
   * are worth seeing, and only one of them is a turn.
   */
  const [spokenLines, setSpokenLines] = useState<VoiceTranscriptLine[]>([])

  // The same cache entry the config panel and the mic button read, so renaming
  // the agent over there reaches the transcript labels without a reload.
  const voiceConfig = useQuery({
    queryKey: agentQueryKeys.voice(),
    queryFn: getVoiceConfig,
    staleTime: 30_000,
  })
  const voiceName = voiceConfig.data?.data.voice_agent_name || 'Agent'

  /**
   * How many messages existed when each spoken line was first seen.
   *
   * Speech and messages are interleaved by **anchoring**, not by sorting on a
   * clock. Sorting was the first attempt and it was wrong: a message carries no
   * timestamp, so one had to be invented at first render, and any drift between
   * that and the moment a line opened reordered the thread. Messages now render
   * in exactly the order `messages` holds them, which is the order that was
   * always correct, and each line is placed after the message that had just
   * been said when it was heard.
   */
  const lineAnchors = useRef(new Map<string, number>())

  /** Spoken lines grouped by the message index they follow. */
  const linesByAnchor = useMemo(() => {
    const grouped = new Map<number, VoiceTranscriptLine[]>()
    for (const line of spokenLines) {
      let anchor = lineAnchors.current.get(line.id)
      if (anchor === undefined) {
        anchor = messages.length
        lineAnchors.current.set(line.id, anchor)
      }
      const bucket = grouped.get(anchor)
      if (bucket) bucket.push(line)
      else grouped.set(anchor, [line])
    }
    // The controller keeps only the most recent lines, so an anchor for a line
    // that has scrolled out of it will never be read again. Dropping them here
    // keeps this map the same size as the transcript instead of growing for as
    // long as the page is open.
    if (lineAnchors.current.size > spokenLines.length) {
      const live = new Set(spokenLines.map((line) => line.id))
      for (const id of lineAnchors.current.keys()) {
        if (!live.has(id)) lineAnchors.current.delete(id)
      }
    }
    return grouped
  }, [messages.length, spokenLines])

  /** What to speak while a run waits for approval, read at frame time. */
  const awaitingApprovalLine = useRef('That needs your approval before I can place it.')

  const handleSpokenLine = useCallback(
    (role: 'trader' | 'agent', text: string) => {
      void recordVoiceTranscript(role, text, conversationIdRef.current).then((opened) => {
        // The first line of a spoken session opens a thread. Adopting it here
        // is what keeps the whole session - the lines the agent never saw, and
        // the turns it did - in one place an operator can open again later.
        if (opened != null && conversationIdRef.current == null) {
          conversationIdRef.current = opened
          setConversation(opened)
        }
      })
    },
    [setConversation]
  )

  const conversationIdRef = useRef<number | null>(conversationId ?? null)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    conversationIdRef.current = conversationId ?? null
  })

  /**
   * Run one spoken question as an ordinary turn and return what to say.
   *
   * This is what puts a spoken exchange on screen. The question goes through
   * the same `send` a typed one uses, so it appears as a user message, the
   * answer streams into the same list, and the tool timeline and any chart
   * render exactly as they do for typing. Only the words come back here.
   */
  const askByVoice = useCallback(
    async (question: string): Promise<string> => {
      const collector = { text: '' }
      spokenAnswer.current = collector
      try {
        // The voice surface for this turn only: it decides the tools and asks
        // for an answer short enough to listen to. The conversation, the model
        // and the message list are shared with the typed surface.
        await send(question, { surface: 'voice', webSearch: lastWebSearch.current })
      } finally {
        spokenAnswer.current = null
      }
      return collector.text
    },
    [send]
  )

  const threadRef = useRef<HTMLDivElement>(null)

  const totals = useMemo(() => sumUsage(messages.map((message) => message.usage)), [messages])

  const pin = conversationPin(
    threadEngine,
    conversationId !== null && (hadTurns || holdsTurns(messages))
  )

  // The composer and the sidebar wait for a compaction or a fresh start, so the
  // next question is read after it and its divider lands in the chat it was
  // asked for.
  const modelWindow = useModelWindow(modelId)
  const context = useContextControls({
    conversationId,
    messages,
    running,
    modelId: chatModel,
    modelWindow,
    onDivider: appendCompaction,
    onUndone: removeCompaction,
  })
  const compacting = context.compacting || context.startingFresh
  const undoable = undoableFreshStart(messages, running)

  usePinNewestQuestion(threadRef, messages)
  const [foundMessage, setFoundMessage] = useState<number | null>(null)
  const clearFound = useCallback(() => setFoundMessage(null), [])
  useFocusMessage(threadRef, messages, foundMessage, clearFound)

  /**
   * The web-search switch as the last sent turn had it.
   *
   * The composer owns that switch, so a retry or an edit, which do not go
   * through the composer, would otherwise silently re-enable search on a
   * conversation the operator had turned it off for.
   */
  const lastWebSearch = useRef(true)
  // The bot whose job the next message describes, after Something else on its setup card.
  const [describingFor, setDescribingFor] = useState<number | null>(null)
  const setupOffered = conversationId === null && messages.length === 0 && offersSetup(bot)
  const describing = setupOffered && describingFor === botId

  const handleSend = useCallback(
    (text: string, turn: ComposerTurn) => {
      lastWebSearch.current = turn.webSearch
      setDescribingFor(null)
      void send(text, describing ? { ...turn, setup: true } : turn)
    },
    [describing, send]
  )

  const handleSetupPick = useCallback(
    (job: string) => {
      void send(job, { setup: true, webSearch: lastWebSearch.current })
    },
    [send]
  )

  const handleSetupOther = useCallback(() => {
    setDescribingFor(botId)
    prefillComposer('')
  }, [botId])

  const handleStop = useCallback(() => {
    void stop()
  }, [stop])

  const handleConfirm = useCallback(
    (decisions: Record<string, boolean>) => {
      void confirm(decisions)
    },
    [confirm]
  )

  // The sidebar has already fetched the conversation and hydrated it, so the
  // thread is switched in one commit: the id the next message continues, and
  // the stored turns with their tools, notices and usage on them.
  const retryableId = useMemo(() => retryableReply(messages), [messages])

  /** The most recent question, which is what a retry replaces. */
  const lastUserMessage = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === 'user') return messages[index]
    }
    return null
  }, [messages])

  /**
   * Replace a question and discard everything after it.
   *
   * The truncation happens on the SERVER first and the local state is rebuilt
   * from what it removed. Splicing locally and letting the server catch up
   * would look identical and be wrong: agno keeps its own copy of the
   * conversation, and a purely local edit leaves the model still answering the
   * question that was just rewritten.
   *
   * A message with no numeric id has never been stored, which happens when a
   * turn is still in flight. There is nothing to truncate, so it is refused
   * rather than silently sending a second question into the same thread.
   */
  const handleEdit = useCallback(
    (messageId: string, text: string) => {
      // Message ids are `stored-<row>` once the server has told us the row, and
      // a local counter like `user-3` before that. Only the first can be
      // truncated, because truncation names rows by database id.
      const match = /^stored-(\d+)$/.exec(messageId)
      const numericId = match ? Number(match[1]) : Number.NaN
      if (!conversationId || !Number.isFinite(numericId)) {
        // Never a silent return. An edit that quietly reverts is exactly what
        // this looked like before the id was carried back from the server.
        setEditError('That message cannot be edited yet. Wait for the turn to finish, then retry.')
        return
      }
      setEditError(null)
      void truncateConversation(conversationId, numericId)
        .then(() => {
          setConversation(
            conversationId,
            messages.slice(
              0,
              messages.findIndex((item) => item.id === messageId)
            )
          )
          send(text, { webSearch: lastWebSearch.current })
        })
        .catch((cause) => {
          // The answer is still on screen and the question unchanged, which is
          // the right place to fail: nothing has been half-removed.
          setEditError(agentErrorMessage(cause, 'Could not edit that message'))
        })
    },
    [conversationId, messages, send, setConversation]
  )

  /**
   * Answer the last question again, after a failure or an unsatisfying answer.
   *
   * This is an edit that changes nothing, so it goes through `handleEdit`
   * rather than beside it. Sending the text again on its own looked right and
   * was not: it appended a second copy of the question and a second answer, so
   * one retry left the thread holding the same question twice, and agno was
   * still carrying the answer the operator had just rejected. Replacing the
   * question with itself removes the old answer on the server first, which is
   * what "try again" means.
   */
  const handleRetry = useCallback(() => {
    if (!lastUserMessage) return
    handleEdit(lastUserMessage.id, lastUserMessage.content)
  }, [handleEdit, lastUserMessage])

  /** Follow the answer an opened chat is still writing, or reload it once that has ended. */
  const followAnswer = useCallback(
    async (id: number) => {
      if (await rejoin()) return
      const detail = await getConversation(id).catch(() => null)
      if (detail && conversationIdRef.current === id) {
        setConversation(id, hydrateMessages(detail.messages, detail.openRequests))
      }
    },
    [rejoin, setConversation]
  )

  /** Put a stored chat on screen, as the sidebar or the address opened it. */
  const showConversation = useCallback(
    (id: number, loaded: AgentMessage[], conversation: Conversation) => {
      // Ahead of the commit, so the route effect sees this chat as already open.
      conversationIdRef.current = id
      setThreadEngine(conversation.engine_kind ?? null)
      setModelError(null)
      setRouteError(null)
      setBotId(conversation.bot_id ?? null)
      setChatModel(conversation.model_id ?? null)
      const turned = conversation.has_turns === true || holdsTurns(loaded)
      setHadTurns(turned)
      setFollowsLastPick(!turned)
      setConversation(id, loaded)
      if (conversation.running) void followAnswer(id)
    },
    [followAnswer, setConversation, setThreadEngine]
  )

  const reopenChat = useCallback(
    (id: number, detail: ConversationDetail) =>
      showConversation(
        id,
        hydrateMessages(detail.messages, detail.openRequests),
        detail.conversation
      ),
    [showConversation]
  )
  useAnsweredElsewhere({ conversationId, messages, running, reopen: reopenChat })
  const checkBacks = useCheckBacks(conversationId)
  const watches = useWatches(conversationId)
  const reportChannels = useReportChannels()
  const tradingEnabled = settings.data?.data.trading_enabled ?? false
  const showUsage = settings.data?.data.show_usage ?? false
  const showToolCalls = settings.data?.data.show_tool_calls ?? false
  const colorBubble = settings.data?.data.color_user_bubbles ?? true
  const stamped = useStampedIds(messages)
  const followUps = useFollowUps({
    conversationId,
    running,
    messages,
    reopen: reopenChat,
    tradingEnabled,
    effort,
    followUpDefault: settings.data?.data.follow_up_default,
  })
  const { queue: waiting, onFollowUp } = followUps

  const handleFollowUp = useCallback(
    (text: string, turn: ComposerTurn, choice: FollowUp) => {
      lastWebSearch.current = turn.webSearch
      onFollowUp?.(text, turn, choice)
    },
    [onFollowUp]
  )

  const answerable = !running || conversationId !== null
  const mascotState = running ? 'working' : 'idle'
  const headerBeat = useTurnBeat(running, botId == null ? 'builtin' : String(botId), error != null)
  const sendAnswer = useCallback(
    (text: string) => handleSend(text, { webSearch: lastWebSearch.current, attachments: [] }),
    [handleSend]
  )
  const { answer: handleAnswer, fromView: sendFromView } = useNextTurns(
    running,
    conversationId ?? null,
    sendAnswer
  )
  const viewHost = useMemo(
    () => ({ conversationId: conversationId ?? null, sendMessage: sendFromView }),
    [conversationId, sendFromView]
  )
  const turnTools = useMemo(() => messages.map((message) => message.tools), [messages])

  const handleSelectConversation = useCallback(
    (id: number, loaded: AgentMessage[], conversation: Conversation, focus?: number) => {
      showConversation(id, loaded, conversation)
      setFoundMessage(focus ?? null)
      navigate(`/agent/c/${id}`)
    },
    [navigate, showConversation]
  )

  /** An empty thread with `nextBot`; nothing is stored until it is asked something. */
  const startChat = useCallback(
    (nextBot: number | null) => {
      conversationIdRef.current = null
      setThreadEngine(null)
      setModelError(null)
      setBotId(nextBot)
      setChatModel(null)
      setFollowsLastPick(true)
      setHadTurns(false)
      reset()
    },
    [reset, setThreadEngine]
  )

  const handleNewChat = useCallback(
    (nextBot: number | null) => {
      setRouteError(null)
      startChat(nextBot)
      navigate(chatPath(nextBot))
    },
    [navigate, startChat]
  )

  const ownBots = botListing.data?.bots ?? NO_BOTS
  const welcomeBot = (created: Bot) => {
    queryClient.setQueryData<BotListing>(agentQueryKeys.bots(), (listing) =>
      listing ? { ...listing, bots: [...listing.bots, created] } : listing
    )
    handleNewChat(created.id)
    setPanel({ botId: created.id, tab: 'details', pages: [] })
  }
  const newBot = useMutation({
    mutationFn: createBot,
    onSuccess: (created) => {
      setCreatingBot(false)
      welcomeBot(created)
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots(), exact: true })
    },
  })

  const handleBotDeleted = (id: number) => {
    setPanel((current) => (current?.botId === id ? null : current))
    if (id === botId) setBotId(null)
  }

  const handleBotArchived = (id: number) => {
    setPanel((current) => (current?.botId === id ? null : current))
    if (id === botId) handleNewChat(null)
  }

  const panelOpenFor = (id: number | null) => panel !== null && panel.botId === id
  const togglePanel = (id: number | null) =>
    setPanel((current) => (current?.botId === id ? null : { botId: id, tab: 'details', pages: [] }))

  // A token per open, so an address the operator has already left cannot land.
  const routeToken = useRef(0)

  /**
   * Follow the address: back, forward, a reload and a link all land here. Only
   * a change of address runs it, so a new chat taking its id from its first
   * answer, which changes the chat but not the address, never resets it.
   */
  const followRoute = useEffectEvent((id: number | null, nextBot: number | null) => {
    routeToken.current += 1
    if (id === null) {
      if (conversationIdRef.current !== null || nextBot !== botId) startChat(nextBot)
      return
    }
    if (id === conversationIdRef.current) return
    const token = routeToken.current
    void getConversation(id)
      .then((detail) => {
        if (routeToken.current !== token) return
        showConversation(
          id,
          hydrateMessages(detail.messages, detail.openRequests),
          detail.conversation
        )
      })
      .catch((cause) => {
        if (routeToken.current !== token) return
        setRouteError(agentErrorMessage(cause, 'Could not open that chat'))
        // Back to the chat still on screen, so the address names what is shown.
        const shown = conversationIdRef.current
        navigate(shown === null ? chatPath(botId) : `/agent/c/${shown}`, { replace: true })
      })
  })

  useEffect(() => {
    followRoute(routeId, routeBot)
  }, [routeId, routeBot])

  /** A settings card's address opens the bot's panel at that switch, then leaves the address. */
  const openSettings = useEffectEvent((value: string) => {
    const view = viewForSettings(value)
    if (view !== null) setPanel({ botId: routeBot ?? botId, ...view })
    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current)
        next.delete('settings')
        return next
      },
      { replace: true }
    )
  })

  const routeChatShown = routeId === null || conversationId === routeId
  useEffect(() => {
    if (routeSettings !== null && routeChatShown) openSettings(routeSettings)
  }, [routeSettings, routeChatShown])

  // A new chat's first answer gives it an id; the address takes it without a
  // second history entry.
  useEffect(() => {
    if (conversationId !== null && routeId === null) {
      navigate(`/agent/c/${conversationId}`, { replace: true })
    }
  }, [conversationId, navigate, routeId])

  const moveModel = useMutation({
    mutationFn: ({ id, next }: { id: number; next: number | null }) =>
      setConversationModel(id, next),
    onSuccess: (row) => {
      if (conversationIdRef.current !== row.id) return
      setChatModel(row.model_id)
      void queryClient.invalidateQueries({ queryKey: [...agentQueryKeys.all, 'conversations'] })
    },
    onError: (cause) => {
      setModelError(agentErrorMessage(cause, "Could not change this chat's model"))
    },
  })

  /** A new chat keeps the pick until its first message; an open one moves now. */
  const handleModelChange = useCallback(
    (next: number | null) => {
      setModelError(null)
      if (next !== null) rememberPick(next)
      if (conversationId === null) setChatModel(next)
      else moveModel.mutate({ id: conversationId, next })
    },
    [conversationId, moveModel, rememberPick]
  )

  const panelBot = panel === null ? null : botOf(botListing.data, panel.botId)

  const phone = useIsMobile()
  const modelPicker = (
    <ModelPicker
      value={chatModel}
      onChange={handleModelChange}
      effort={effort}
      onEffortChange={setEffort}
      disabled={running || moveModel.isPending}
      pin={pin}
      follow={{ botName, modelId: bot?.model_id ?? pick }}
      onManage={() => navigate('/agent/config')}
    />
  )

  return (
    <ViewHostContext.Provider value={viewHost}>
      <div
        data-agent-ui
        className="group/agent relative flex min-h-0 min-w-0 flex-1 overflow-hidden max-md:has-[>aside[aria-label=Conversations]]:flex-col"
      >
        {/* The sidebar owns its own width and its own right border; the column
            beside it is min-w-0 so a wide tool result shrinks the thread rather
            than pushing the page sideways. Below 768 an open list stacks above
            the chat instead, so the chat keeps the full width. */}
        <ConversationSidebar
          activeId={conversationId}
          activeBotId={botId}
          surface={AGENT_SURFACES}
          busy={compacting}
          answering={running}
          onNewChat={handleNewChat}
          onSelect={handleSelectConversation}
          onFocusMessage={setFoundMessage}
          onEditBot={(edited) => setPanel({ botId: edited.id, tab: 'details', pages: [] })}
          onCreateBot={() => setCreatingBot(true)}
          onOpenMemory={setMemoryOf}
          onOpenJournal={(journalBot) =>
            setPanel({ botId: journalBot.id, tab: 'journal', pages: [] })
          }
          onExportBot={setExportOf}
          onDeleteBot={setDeletingBot}
          onArchiveBot={setArchivingBot}
        />
        <MemoryPanel
          open={memoryOf !== null}
          bot={memoryOf}
          onOpenChange={(open) => {
            if (!open) setMemoryOf(null)
          }}
        />
        <CreateBotDialog
          open={creatingBot}
          onOpenChange={(open) => {
            setCreatingBot(open)
            if (!open) newBot.reset()
          }}
          suggestedName={freshName(ownBots.map((item) => item.name))}
          suggestedColor={freeColor(ownBots.map((item) => item.color))}
          creating={newBot.isPending}
          error={newBot.error ? agentErrorMessage(newBot.error, 'Could not create a bot') : null}
          onCreate={(values) => newBot.mutate(values)}
          onImportFile={(file) => {
            setCreatingBot(false)
            newBot.reset()
            setImporting(file)
          }}
        />
        <ExportBotDialog bot={exportOf} onClose={() => setExportOf(null)} />
        <ImportBotDialog
          file={importing}
          onClose={() => setImporting(null)}
          onImported={(botId) => {
            setImporting(null)
            void queryClient
              .refetchQueries({ queryKey: agentQueryKeys.bots(), exact: true })
              .then(() => {
                if (botId === null) return
                handleNewChat(botId)
                setPanel({ botId, tab: 'details', pages: [] })
              })
          }}
        />
        <DeleteBotDialog
          bot={deletingBot}
          builtinName={builtin.name}
          onClose={() => setDeletingBot(null)}
          onDeleted={handleBotDeleted}
        />
        <ArchiveBotDialog
          bot={archivingBot}
          onClose={() => setArchivingBot(null)}
          onArchived={handleBotArchived}
        />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {/* Chrome spans the surface. Only the reading column is capped. */}
          {/* A 44 band. On a phone the folded conversation icons sit over its
              left end, so it leaves them room there; with the list open above
              it, the icons are in the list and it needs no room. */}
          <header className="flex h-11 shrink-0 items-center gap-3 border-b border-line px-3 [--tw-border-style:var(--rule-style)] max-md:pl-24 max-md:group-has-[>aside[aria-label=Conversations]]/agent:pl-3 xl:px-4">
            <h1 className="flex min-w-0 items-center gap-2 text-base font-semibold tracking-tight text-foreground">
              <button
                type="button"
                onClick={() => togglePanel(botId)}
                aria-expanded={panelOpenFor(botId)}
                className="flex min-w-0 items-center gap-2 rounded-md px-1 py-0.5 transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none"
                title={`About ${botName}`}
              >
                <BotAvatar
                  color={drawn.color}
                  faceColor={drawn.face_color}
                  shape={drawn.shape}
                  size={28}
                  state={mascotState}
                  beat={headerBeat}
                />
                <span className="truncate">{botName}</span>
              </button>
            </h1>
            <div className="ml-auto flex min-w-0 items-center gap-3">
              {/* What the whole conversation has cost, hydrated turns included.
                  New chat lives in the sidebar, which is the one place a thread
                  is started, opened or deleted. */}
              {showUsage && totals.turns > 0 && (
                <div className="hidden items-center gap-1.5 sm:flex">
                  <span className="text-xs leading-none text-text-3">Total</span>
                  <ConversationUsageBadge totals={totals} engineTitle={threadEngineTitle} />
                </div>
              )}
              {/* The only route from the conversation to its own settings. The
                  profile menu carries one too, but an operator who is looking at
                  the chat does not think to open a dropdown three regions away,
                  and the setup screen that used to offer this link is exactly the
                  screen a configured instance never sees again. It sits beside
                  the model picker because adding a model is what the config page
                  is most often opened to do. */}
              {phone ? null : modelPicker}
              <UsedInSession turns={turnTools} />
              <Button
                asChild
                variant="ghost"
                size="icon"
                className="shrink-0 pointer-coarse:size-11"
              >
                <Link to="/agent/config" aria-label="Agent settings">
                  <SlidersHorizontal className="h-4 w-4" aria-hidden />
                </Link>
              </Button>
            </div>
          </header>

          {/* The one scrolling element on the page. overflow-x-hidden is the
              backstop: a message that cannot break scrolls inside its own
              container rather than widening the body. */}
          <div
            ref={threadRef}
            className="relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto"
          >
            {/* Spoken lines count as content. A conversation that is only
                speech - "hi Ava", an acknowledgement, a question the speech model
                answered itself - produces no messages at all, and showing the
                empty state over it loses the whole exchange. */}
            {messages.length === 0 && spokenLines.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
                <BotAvatar
                  color={drawn.color}
                  faceColor={drawn.face_color}
                  shape={drawn.shape}
                  size={64}
                />
                {setupOffered ? (
                  describing ? (
                    <p className="max-w-sm text-sm leading-relaxed text-text-2">
                      Describe the job below, and {botName} sets itself up for it.
                    </p>
                  ) : (
                    <SetupCard
                      botName={botName}
                      disabled={running}
                      onPick={handleSetupPick}
                      onOther={handleSetupOther}
                    />
                  )
                ) : conversationId === null ? (
                  <>
                    <p className="text-sm font-semibold text-foreground">Ask {botName}</p>
                    <p className="max-w-sm text-sm leading-relaxed text-text-2">
                      It reads your platform through the same service layer the rest of OpenAlgo
                      uses, and it can write an OpenAlgo strategy or a Flow workflow for you to
                      review.
                    </p>
                  </>
                ) : (
                  /* A conversation is open and holds nothing. Saying so matters:
                     the welcome copy above is what an operator sees with nothing
                     selected at all, so reusing it here reads as a thread that
                     failed to load rather than one that is genuinely empty. A row
                     gets into this state when a run was interrupted before its
                     first message was stored. */
                  <>
                    <p className="text-sm font-semibold text-foreground">
                      This conversation is empty
                    </p>
                    <p className="max-w-sm text-sm leading-relaxed text-text-2">
                      Nothing was stored against it, which happens when a run was interrupted before
                      it answered. Ask something below to carry on in this thread.
                    </p>
                  </>
                )}
              </div>
            ) : (
              <div className={cn(COLUMN, 'space-y-6 px-3 py-4 md:px-4')}>
                {/* A quiet record of what was actually said out loud, placed
                    after the message that had just been said when it was heard.
                    Messages themselves render in the order `messages` holds them
                    and are never reordered. */}
                {(linesByAnchor.get(0) ?? []).map((line) => (
                  <SpokenLine key={line.id} line={line} agentName={voiceName} />
                ))}
                {messages.map((message, index) => (
                  <Fragment key={message.id}>
                    {message.at !== null && stamped.has(message.id) && (
                      <TimeStampLine at={message.at} />
                    )}
                    <Message
                      message={message}
                      mascotColor={drawn.color}
                      mascotFace={drawn.face_color}
                      mascotShape={drawn.shape}
                      onConfirm={handleConfirm}
                      onEdit={message.role === 'user' ? handleEdit : undefined}
                      onRetry={message.id === retryableId ? handleRetry : undefined}
                      onUndoFreshStart={
                        message.id === undoable ? context.undoFreshStart : undefined
                      }
                      onAnswer={
                        answerable && message.role === 'assistant' && index === messages.length - 1
                          ? handleAnswer
                          : undefined
                      }
                      busy={running}
                      showUsage={showUsage}
                      showToolCalls={showToolCalls}
                      colorBubble={colorBubble}
                    />
                    {(linesByAnchor.get(index + 1) ?? []).map((line) => (
                      <SpokenLine key={line.id} line={line} agentName={voiceName} />
                    ))}
                  </Fragment>
                ))}
                {/* Lets the newest question reach the top of the viewport even
                    when the answer under it is only a line long. */}
                <div className="h-[40vh]" aria-hidden />
              </div>
            )}
          </div>

          <div className="shrink-0">
            <div className={cn(COLUMN, 'space-y-2 px-3 pt-2 pb-3 md:px-4')}>
              {(error || editError || modelError || routeError) && (
                <Alert variant="destructive" className="py-2">
                  <AlertCircle className="h-4 w-4" aria-hidden />
                  <AlertDescription className="text-xs">
                    {error || editError || modelError || routeError}
                  </AlertDescription>
                </Alert>
              )}
              {showUsage && (
                <ConversationUsageBadge
                  totals={totals}
                  engineTitle={threadEngineTitle}
                  className="px-1 sm:hidden"
                />
              )}
              <CheckBacks
                items={checkBacks.items}
                error={checkBacks.error}
                botName={botName}
                onCancel={checkBacks.cancel}
                channels={reportChannels.channels}
                onSendTo={checkBacks.sendTo}
              />
              <Watches
                items={watches.items}
                error={watches.error}
                botName={botName}
                onCancel={watches.cancel}
                channels={reportChannels.channels}
                onSendTo={watches.sendTo}
              />
              <QueuedMessages
                items={waiting.items}
                running={running}
                canSteer={followUps.steers}
                waitsOnCard={followUps.waitsOnCard}
                botName={botName}
                error={waiting.error}
                onRemove={waiting.remove}
                onEdit={followUps.onEdit}
                onSteer={waiting.steer}
                onRestart={waiting.restart}
              />
              {describing ? (
                <div className="flex items-center gap-2 self-start rounded-full bg-raised px-3 py-1 text-xs text-text-2">
                  <span>Your next message is the job {botName} sets itself up for</span>
                  <button
                    type="button"
                    onClick={() => setDescribingFor(null)}
                    aria-label="Back to the starting points"
                    className="rounded-full p-0.5 hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring pointer-coarse:p-2"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden />
                  </button>
                </div>
              ) : null}
              <Composer
                onSend={handleSend}
                onStop={handleStop}
                onFollowUp={onFollowUp ? handleFollowUp : undefined}
                steers={followUps.steers}
                followUpDefault={followUps.followUpDefault}
                botName={botName}
                botColor={drawn.color}
                onCommand={context.handleCommand}
                contextControl={<ContextRing controls={context} />}
                onShortcut={context.shortcut}
                running={running}
                disabled={compacting}
                // The same row the picker is showing, so the attach control and
                // the turn agree about which model has to read the file.
                modelId={modelId}
                controls={
                  <>
                    {phone ? modelPicker : null}
                    <ChatCommandLevel conversationId={conversationId} disabled={running} />
                    {/* Renders nothing unless voice is configured and switched
                        on. A spoken turn runs on the same model the picker beside
                        it is showing, so the answer does not change character
                        when the question is spoken instead of typed. */}
                    <VoiceButton
                      modelId={modelId}
                      tradingEnabled={settings.data?.data.trading_enabled ?? false}
                      ask={askByVoice}
                      onSpokenLine={handleSpokenLine}
                      onTranscript={setSpokenLines}
                      onController={(controller) => {
                        voiceController.current = controller
                      }}
                      disabled={running}
                    />
                  </>
                }
              />
            </div>
          </div>
        </div>
        {panel !== null && panelBot !== null ? (
          <BotSidePanel
            key={panel.botId ?? BUILTIN_REF}
            bot={panelBot}
            builtinName={builtin.name}
            toolkits={botListing.data?.toolkits ?? []}
            surface={AGENT_SURFACES}
            activeId={conversationId}
            running={running && panel.botId === botId}
            state={panel.botId === botId ? mascotState : 'idle'}
            view={panel}
            onViewChange={(view) => setPanel((current) => current && { ...current, ...view })}
            onClose={() => setPanel(null)}
            onOpenMemory={setMemoryOf}
            onSelectChat={(id) => navigate(`/agent/c/${id}`)}
            onNewChat={handleNewChat}
            onDeleted={handleBotDeleted}
          />
        ) : null}
      </div>
    </ViewHostContext.Provider>
  )
}

/**
 * One line of the spoken conversation.
 *
 * Deliberately quieter than a message: it is a record of what was said in the
 * room, not of what the agent decided, and the two are different things even
 * when they describe the same turn.
 */
function SpokenLine({ line, agentName }: { line: VoiceTranscriptLine; agentName: string }) {
  return (
    <p
      className={cn(
        'border-l-2 border-line-strong pl-3 text-xs leading-relaxed',
        line.role === 'trader' ? 'text-foreground' : 'text-text-2',
        !line.final && 'opacity-60'
      )}
    >
      <span className="mr-1.5 font-medium opacity-70">
        {line.role === 'trader' ? 'You' : agentName}
      </span>
      {line.text}
    </p>
  )
}

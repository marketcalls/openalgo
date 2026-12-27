/**
 * The built-in OpenAlgo bot, docked beside the chart.
 *
 * This is the bot's own chat, not a second agent: the thread is
 * `useAgentStream` on `surface: 'chart'`, the turns are the `/agent` page's
 * `Message`, the box is its `Composer`, and the model picker, the setup gate,
 * the views, the check-backs and the watches are the ones `/agent` renders. A
 * conversation started here is one of the bot's chats, listed on `/agent` with
 * a Trading tag and continued there without the chart.
 *
 * What the panel adds is the chart:
 *
 * - **The context is read fresh at send time**, never captured at mount, so a
 *   question asked after changing the symbol is about what is on screen.
 * - **A chip fills the composer and never sends**, through the same prefill
 *   channel the answer's own controls use.
 * - **Drawing commands go straight to the terminal** (`onChartCommand`).
 *
 * Orders pause for approval here exactly as on `/agent`: the panel asks for
 * trading only while the operator's switch is on, and the server ANDs that
 * with the same switch again.
 *
 * The header draws the bot's own look and name and opens the same bot panel
 * `/agent` does, over this column, so its look, model, tools, connectors,
 * skills, automations, journal and memory are changed here too. Its model is
 * chosen as a chat's on `/agent` is: the chat's own, else the bot's, else the
 * default.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, Inbox as InboxIcon, SquarePen } from 'lucide-react'
import {
  Fragment,
  type RefObject,
  useCallback,
  useEffect,
  useEffectEvent,
  useInsertionEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useNavigate } from 'react-router'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BuiltinBot,
  type Conversation,
  type ConversationDetail,
  getConversation,
  getSettings,
  type ListConversationsParams,
  listBots,
  listConversations,
  type ReasoningEffort,
  setConversationModel,
  type ToolCall,
} from '@/api/agent'
import { AgentSetupGate, useAgentConfigured } from '@/components/agent/AgentSetupGate'
import { BotAvatar } from '@/components/agent/BotAvatar'
import { BotSidePanel } from '@/components/agent/bot-panel/BotSidePanel'
import { ChatCommandLevel } from '@/components/agent/ChatCommandLevel'
import { CheckBacks } from '@/components/agent/CheckBacks'
import { Composer, type ComposerTurn } from '@/components/agent/Composer'
import { ContextRing } from '@/components/agent/ContextRing'
import { MemoryPanel } from '@/components/agent/MemoryPanel'
import { Message } from '@/components/agent/Message'
import { TimeStampLine } from '@/components/agent/MessageTime'
import { ModelPicker } from '@/components/agent/ModelPicker'
import { UsedInSession } from '@/components/agent/mcpApps/UsedInSession'
import { QueuedMessages } from '@/components/agent/QueuedMessages'
import { Watches } from '@/components/agent/Watches'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { type BacktestOnChart, BacktestOnChartContext } from '@/lib/agent/backtestOnChart'
import { builtinOf } from '@/lib/agent/builtinBot'
import { useCheckBacks } from '@/lib/agent/checkBacks'
import { prefillComposer } from '@/lib/agent/composer'
import { conversationPin, useEngineSetupReason } from '@/lib/agent/engines'
import type { FollowUp } from '@/lib/agent/followUp'
import { hydrateMessages } from '@/lib/agent/hydrate'
import { INBOX_PATH, inboxLabel, useInbox } from '@/lib/agent/inbox'
import type { MemoryBot } from '@/lib/agent/memory'
import type { PanelView } from '@/lib/agent/panelPages'
import { formatRelative } from '@/lib/agent/relativeTime'
import { useReportChannels } from '@/lib/agent/routines'
import { useAnsweredElsewhere } from '@/lib/agent/storedThread'
import type { AgentChartCommand } from '@/lib/agent/stream'
import { useStampedIds } from '@/lib/agent/timeStamps'
import { type AgentMessage, useAgentStream } from '@/lib/agent/useAgentStream'
import { undoableFreshStart, useContextControls } from '@/lib/agent/useContextControls'
import { useFollowUps, useNextTurns } from '@/lib/agent/useFollowUps'
import { useLastPick } from '@/lib/agent/useModelChoice'
import { useModelWindow } from '@/lib/agent/useModelWindow'
import { useThreadEngine } from '@/lib/agent/useThreadEngine'
import { usePinNewestQuestion } from '@/lib/agent/useThreadScroll'
import { ViewHostContext } from '@/lib/agent/viewScope'
import { useWatches } from '@/lib/agent/watches'
import type { ChartContext } from '@/lib/trading/chartContract'
import { ChromeIcon, lineStroke24 } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { PANEL_HEADER, PanelShell } from './panelShell'
import { COUNT, FOCUS, HELP, RULE } from './panels/panelStyles'

/** The header's icon controls: the app's ghost button at 28, in the secondary text colour. */
const HEADER_ICON = 'size-7 shrink-0 text-text-2 hover:bg-raised hover:text-foreground'

/**
 * The starting prompts, and deliberately four: each is a thing the agent can
 * do on the chart in front of the operator, written as the sentence a person
 * would type. `fill` receives the live context, which is why the labels stay
 * generic: a label naming a symbol would go stale between renders.
 */
const CHIPS: { label: string; fill: (context: ChartContext | null) => string }[] = [
  {
    label: 'Analyse this chart',
    fill: (context) =>
      context
        ? `Analyse the ${context.symbol} ${context.interval} chart: trend, structure and momentum.`
        : 'Analyse the chart I am looking at: trend, structure and momentum.',
  },
  {
    label: 'Draw demand and supply',
    fill: () => 'Draw the demand and supply zones on this chart.',
  },
  {
    label: 'Candlestick patterns',
    fill: () => 'Identify the candlestick patterns on this chart and mark them.',
  },
  {
    label: 'Read my drawings',
    fill: () => 'Look at the drawings I have made on this chart and tell me what you make of them.',
  },
]

/** The panel's own chats: the built-in bot's, opened beside the chart. */
const RECENT_CHATS: ListConversationsParams = {
  bot_id: 'builtin',
  opened_on: 'trading',
  limit: 20,
}

const OPEN_FAILED = 'Could not open that conversation. It may have been deleted.'
/** The bot panel lists every chat of the bot, as it does on `/agent`. */
const BOT_CHAT_SURFACES = ['chat', 'voice'] as const
const NOT_A_PANEL_CHAT = 'That chat was opened on the Agent page. Continue it there.'

/** The chat open in the panel, so closing and reopening the panel comes back to it. */
const OPEN_CHAT_KEY = 'oa-trading-agent-chat'

function readOpenChat(): number | null {
  try {
    const raw = window.sessionStorage.getItem(OPEN_CHAT_KEY)
    return raw && /^\d+$/.test(raw) ? Number(raw) : null
  } catch {
    return null
  }
}

function writeOpenChat(id: number | null): void {
  try {
    if (id === null) window.sessionStorage.removeItem(OPEN_CHAT_KEY)
    else window.sessionStorage.setItem(OPEN_CHAT_KEY, String(id))
  } catch {
    // Not remembered; the recent list still reopens it.
  }
}

/** The panel's recent chats, read only while the list is open. */
function RecentChats({
  conversationId,
  disabled,
  onOpen,
  onOpenOnAgentPage,
}: {
  conversationId: number | null
  disabled: boolean
  onOpen: (id: number) => void
  onOpenOnAgentPage: (id: number) => void
}) {
  const [open, setOpen] = useState(false)
  const recent = useQuery({
    queryKey: agentQueryKeys.conversations(RECENT_CHATS),
    queryFn: () => listConversations(RECENT_CHATS),
    enabled: open,
    staleTime: 0,
  })

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className={cn(HEADER_ICON, 'data-[state=open]:bg-pressed')}
          disabled={disabled}
          aria-label="Recent chats"
          title="Recent chats"
        >
          <ChromeIcon id="recent" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72 max-w-[calc(100vw-2rem)]">
        <DropdownMenuLabel className="text-xs font-normal text-text-3">
          Chats opened beside the chart
        </DropdownMenuLabel>
        {recent.isPending ? (
          <p className="px-2 py-1.5 text-xs text-text-3">Loading chats</p>
        ) : recent.isError ? (
          <p className="px-2 py-1.5 text-xs text-loss">
            {agentErrorMessage(recent.error, 'Could not load the chats')}
          </p>
        ) : (recent.data ?? []).length === 0 ? (
          <p className="px-2 py-1.5 text-xs text-text-3">
            No chats yet. Ask something below to start one.
          </p>
        ) : (
          (recent.data ?? []).map((chat) => (
            <DropdownMenuItem
              key={chat.id}
              onSelect={() => onOpen(chat.id)}
              aria-current={chat.id === conversationId ? 'true' : undefined}
              className="flex min-w-0 items-center gap-2 text-xs aria-[current=true]:bg-raised"
            >
              <span className="min-w-0 flex-1 truncate">{chat.title || 'New chat'}</span>
              <span className="shrink-0 font-mono text-xs text-text-3">
                {chat.running ? 'Answering' : formatRelative(chat.updated_at)}
              </span>
            </DropdownMenuItem>
          ))
        )}
        {conversationId !== null && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => onOpenOnAgentPage(conversationId)}>
              <ExternalLink className="size-3.5" strokeWidth={lineStroke24(14)} aria-hidden />
              Open this chat in the Agent page
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function EmptyThread({ bot, tradingEnabled }: { bot: BuiltinBot; tradingEnabled: boolean }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-5 text-center">
      <BotAvatar color={bot.color} faceColor={bot.face_color} shape={bot.shape} size={40} />
      <p className="text-sm font-medium text-foreground">Ask {bot.name} about this chart</p>
      <p className={cn(HELP, 'max-w-[18rem]')}>
        It reads the symbol, interval and bars you are looking at, and it can mark up the chart.{' '}
        {tradingEnabled
          ? 'Orders you ask for wait for your approval here before they are placed.'
          : 'Trading is off in the agent settings, so it places no orders.'}
      </p>
    </div>
  )
}

function PanelHeader({
  bot,
  panelOpen,
  onTogglePanel,
  running,
  blocked,
  waiting,
  turnTools,
  conversationId,
  canStartChat,
  onOpen,
  onStartChat,
}: {
  bot: BuiltinBot
  panelOpen: boolean
  onTogglePanel: () => void
  running: boolean
  blocked: boolean
  waiting: number
  turnTools: ReadonlyArray<readonly ToolCall[]>
  conversationId: number | null
  canStartChat: boolean
  onOpen: (id: number) => void
  onStartChat: () => void
}) {
  const navigate = useNavigate()
  return (
    <div className={cn(PANEL_HEADER, RULE)}>
      <button
        type="button"
        onClick={onTogglePanel}
        aria-expanded={panelOpen}
        title={`About ${bot.name}`}
        className={cn(
          'flex h-7 min-w-0 flex-1 items-center gap-2 rounded-md px-1 text-left transition-colors duration-120 hover:bg-raised aria-expanded:bg-pressed',
          FOCUS
        )}
      >
        <BotAvatar
          color={bot.color}
          faceColor={bot.face_color}
          shape={bot.shape}
          size={20}
          state={running ? 'working' : 'idle'}
          className="shrink-0"
        />
        <span className="min-w-0 truncate text-sm font-medium text-foreground">{bot.name}</span>
      </button>
      <Button
        asChild
        variant="ghost"
        size="sm"
        className="h-7 shrink-0 gap-1 px-1.5 text-text-2 hover:bg-raised hover:text-foreground"
      >
        <Link to={INBOX_PATH} aria-label={inboxLabel(waiting)} title="Inbox">
          <InboxIcon className="size-4" strokeWidth={lineStroke24(16)} aria-hidden />
          {waiting > 0 ? <span className={COUNT}>{waiting}</span> : null}
        </Link>
      </Button>
      <UsedInSession turns={turnTools} />
      {!blocked && (
        <RecentChats
          conversationId={conversationId}
          disabled={running}
          onOpen={onOpen}
          onOpenOnAgentPage={(id) => navigate(`/agent/c/${id}`)}
        />
      )}
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className={HEADER_ICON}
        onClick={onStartChat}
        disabled={running || !canStartChat}
        aria-label="Start a new conversation"
        title="New conversation"
      >
        <SquarePen className="size-4" strokeWidth={lineStroke24(16)} aria-hidden />
      </Button>
    </div>
  )
}

function PanelThread({
  threadRef,
  messages,
  running,
  showUsage,
  showToolCalls,
  colorBubble,
  bot,
  tradingEnabled,
  onConfirm,
  onAnswer,
  onUndoFreshStart,
}: {
  threadRef: RefObject<HTMLDivElement | null>
  messages: AgentMessage[]
  running: boolean
  showUsage: boolean
  showToolCalls: boolean
  colorBubble: boolean
  bot: BuiltinBot
  tradingEnabled: boolean
  onConfirm: (decisions: Record<string, boolean>) => void
  onAnswer: (text: string) => void
  onUndoFreshStart: (dividerId: string) => void
}) {
  const undoable = undoableFreshStart(messages, running)
  const lastAssistantIndex = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === 'assistant') return index
    }
    return -1
  }, [messages])
  const answerable = !running && lastAssistantIndex === messages.length - 1
  const stamped = useStampedIds(messages)

  return (
    // The one scrolling region. Positioned, because the pin reads offsetTop against it.
    <div ref={threadRef} className="relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
      {messages.length === 0 ? (
        <EmptyThread bot={bot} tradingEnabled={tradingEnabled} />
      ) : (
        <div className="space-y-5 px-3 py-3">
          {messages.map((message, index) => (
            <Fragment key={message.id}>
              {message.at !== null && stamped.has(message.id) && <TimeStampLine at={message.at} />}
              <Message
                message={message}
                mascotColor={bot.color}
                mascotFace={bot.face_color}
                mascotShape={bot.shape}
                busy={running}
                showUsage={showUsage}
                showToolCalls={showToolCalls}
                colorBubble={colorBubble}
                onConfirm={onConfirm}
                onAnswer={answerable && index === lastAssistantIndex ? onAnswer : undefined}
                onUndoFreshStart={message.id === undoable ? onUndoFreshStart : undefined}
              />
            </Fragment>
          ))}
          {/* Lets the newest question reach the top even when the answer
              under it is a line long. */}
          <div className="h-[40vh]" aria-hidden />
        </div>
      )}
    </div>
  )
}

function ChartChips({ getChartContext }: { getChartContext: () => ChartContext | null }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {CHIPS.map((chip) => (
        <button
          key={chip.label}
          type="button"
          onClick={() => prefillComposer(chip.fill(getChartContext()))}
          className={cn(
            'h-6 rounded-md bg-raised px-2 text-xs leading-none text-text-2',
            'transition-colors duration-120 hover:bg-pressed hover:text-foreground',
            FOCUS
          )}
        >
          {chip.label}
        </button>
      ))}
    </div>
  )
}

export interface AgentPanelProps {
  /**
   * The chart as it currently is. Called at send time, so it must read the
   * terminal rather than close over a value.
   */
  getChartContext: () => ChartContext | null
  /** Applied by the terminal. Drawing, and clearing what it drew. */
  onChartCommand: (commands: AgentChartCommand[]) => void
  /**
   * The chart as a PNG, for the composer's "Attach chart screenshot". Only
   * this surface has a chart to photograph.
   */
  onCaptureChart?: () => Promise<File | null>
  /**
   * Put a backtest card's trades on the chart, as the chart's own backtest
   * does. Answers false when no chart took them.
   */
  onMarkBacktest?: (markers: readonly unknown[]) => boolean
  /** A stored conversation of this panel to open, as the Inbox's link asks; then `onOpened`. */
  openConversation?: number | null
  onOpened?: () => void
}

export function AgentPanel({
  getChartContext,
  onChartCommand,
  onCaptureChart,
  onMarkBacktest,
  openConversation = null,
  onOpened,
}: AgentPanelProps) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { configured, loading } = useAgentConfigured()
  const engineReason = useEngineSetupReason(!loading && !configured)
  const onChart = useMemo<BacktestOnChart | null>(
    () =>
      onMarkBacktest
        ? {
            chart: () => {
              const context = getChartContext()
              return context
                ? { symbol: context.symbol, exchange: context.exchange, interval: context.interval }
                : null
            },
            mark: onMarkBacktest,
          }
        : null,
    [getChartContext, onMarkBacktest]
  )
  const threadRef = useRef<HTMLDivElement>(null)
  const waiting = useInbox().view.count

  const botListing = useQuery({
    queryKey: agentQueryKeys.bots(),
    queryFn: listBots,
    staleTime: 30_000,
  })
  const builtin = builtinOf(botListing.data)
  const botName = builtin.name
  const [panelView, setPanelView] = useState<PanelView | null>(null)
  const [memoryOf, setMemoryOf] = useState<MemoryBot | null>(null)

  /** The chat's own model, or the one picked for a new chat; null follows the bot. */
  const [chatModel, setChatModel] = useState<number | null>(null)
  /** True until a new chat's first turn; an opened chat never follows the last pick. */
  const [followsLastPick, setFollowsLastPick] = useState(true)
  const [lastPick, rememberPick] = useLastPick(
    botListing.data === undefined ? undefined : builtin.model_id
  )
  const pick = followsLastPick ? lastPick : null
  const modelId = chatModel ?? builtin.model_id ?? pick
  const [effort, setEffort] = useState<ReasoningEffort>('off')
  const [modelError, setModelError] = useState<string | null>(null)
  const [openError, setOpenError] = useState<string | null>(null)

  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
    staleTime: 30_000,
  })
  const tradingEnabled = settings.data?.data.trading_enabled ?? false
  const showUsage = settings.data?.data.show_usage ?? false
  const showToolCalls = settings.data?.data.show_tool_calls ?? false
  const colorBubble = settings.data?.data.color_user_bubbles ?? true

  const { kind: threadEngine, setKind: setThreadEngine, noteTurnStarted } = useThreadEngine(modelId)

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
    surface: 'chart',
    // Null follows the built-in bot's model, which the server reads at the turn.
    modelId: chatModel ?? pick,
    reasoningEffort: effort === 'off' ? null : effort,
    // The server ANDs this with the operator's own trading setting, and every
    // order tool pauses the run for the approval card before reaching a broker.
    tradingEnabled,
    getChartContext,
    onChartCommand,
    onFrame: (frame) => {
      if (frame.type === 'start') noteTurnStarted()
    },
  })

  const modelWindow = useModelWindow(modelId)
  const context = useContextControls({
    conversationId,
    messages,
    running,
    modelId,
    modelWindow,
    onDivider: appendCompaction,
    onUndone: removeCompaction,
  })
  const conversationIdRef = useRef<number | null>(conversationId)
  useInsertionEffect(() => {
    conversationIdRef.current = conversationId
  })
  useEffect(() => {
    if (conversationId !== null) writeOpenChat(conversationId)
  }, [conversationId])

  usePinNewestQuestion(threadRef, messages)
  const pin = conversationPin(threadEngine, conversationId !== null && messages.length > 0)
  const checkBacks = useCheckBacks(conversationId)
  const watches = useWatches(conversationId)
  const reportChannels = useReportChannels()

  /** The web-search switch as the last sent turn had it, for an answer picked on a card. */
  const lastWebSearch = useRef(true)

  const openToken = useRef(0)
  /** Take the thread: a chat still being opened lands only if nothing took it since. */
  const takeThread = useCallback(() => {
    openToken.current += 1
    return openToken.current
  }, [])

  const send = useCallback(
    (...turn: Parameters<typeof sendTurn>) => {
      takeThread()
      if (followsLastPick) {
        setFollowsLastPick(false)
        if (chatModel === null) setChatModel(lastPick)
      }
      return sendTurn(...turn)
    },
    [chatModel, followsLastPick, lastPick, sendTurn, takeThread]
  )

  const handleSend = useCallback(
    (text: string, turn: ComposerTurn) => {
      lastWebSearch.current = turn.webSearch
      setOpenError(null)
      void send(text, turn)
    },
    [send]
  )
  const handleAnswer = useCallback(
    (text: string) => void send(text, { webSearch: lastWebSearch.current, attachments: [] }),
    [send]
  )
  const { fromView: sendFromView } = useNextTurns(running, conversationId, handleAnswer)
  const viewHost = useMemo(
    () => ({ conversationId, sendMessage: sendFromView }),
    [conversationId, sendFromView]
  )
  const turnTools = useMemo(() => messages.map((message) => message.tools), [messages])
  const handleStop = useCallback(() => void stop(), [stop])
  const handleConfirm = useCallback(
    (decisions: Record<string, boolean>) => {
      takeThread()
      void confirm(decisions)
    },
    [confirm, takeThread]
  )

  const startChat = useCallback(() => {
    takeThread()
    conversationIdRef.current = null
    writeOpenChat(null)
    setThreadEngine(null)
    setModelError(null)
    setOpenError(null)
    setChatModel(null)
    setFollowsLastPick(true)
    reset()
  }, [reset, setThreadEngine, takeThread])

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

  const showChat = useCallback(
    (id: number, detail: ConversationDetail) => {
      const conversation: Conversation = detail.conversation
      conversationIdRef.current = id
      setThreadEngine(conversation.engine_kind ?? null)
      setModelError(null)
      setOpenError(null)
      setChatModel(conversation.model_id ?? null)
      setFollowsLastPick(false)
      setConversation(id, hydrateMessages(detail.messages, detail.openRequests))
      if (conversation.running) void followAnswer(id)
    },
    [followAnswer, setConversation, setThreadEngine]
  )

  /** Open a chat of the panel; one opened on `/agent` opens there when `elsewhere` says so. */
  const openChat = useCallback(
    (
      id: number,
      { quiet = false, elsewhere = false }: { quiet?: boolean; elsewhere?: boolean } = {}
    ): Promise<void> => {
      const token = takeThread()
      return getConversation(id)
        .then((detail) => {
          if (openToken.current !== token) return
          if (detail.conversation.opened_on !== 'trading') {
            if (elsewhere) {
              navigate(`/agent/c/${id}`)
              return
            }
            writeOpenChat(null)
            if (!quiet) setOpenError(NOT_A_PANEL_CHAT)
            return
          }
          showChat(id, detail)
        })
        .catch(() => {
          if (openToken.current !== token) return
          writeOpenChat(null)
          if (!quiet) setOpenError(OPEN_FAILED)
        })
    },
    [navigate, showChat, takeThread]
  )

  const restored = useRef(false)
  useEffect(() => {
    if (restored.current) return
    restored.current = true
    if (openConversation !== null) return
    const id = readOpenChat()
    if (id !== null) void openChat(id, { quiet: true })
  }, [openChat, openConversation])

  const openAsked = useEffectEvent((id: number) => {
    void openChat(id).finally(() => onOpened?.())
  })
  useEffect(() => {
    if (openConversation !== null) openAsked(openConversation)
  }, [openConversation])

  useAnsweredElsewhere({ conversationId, messages, running, reopen: showChat })
  const followUps = useFollowUps({
    conversationId,
    running,
    messages,
    reopen: showChat,
    tradingEnabled,
    effort,
    surface: 'chart',
    getChartContext,
    followUpDefault: settings.data?.data.follow_up_default,
  })
  const { queue: waitingMessages, onFollowUp } = followUps
  const handleFollowUp = useCallback(
    (text: string, turn: ComposerTurn, choice: FollowUp) => {
      lastWebSearch.current = turn.webSearch
      setOpenError(null)
      onFollowUp?.(text, turn, choice)
    },
    [onFollowUp]
  )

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

  const shownError = error || modelError || openError
  const blocked = !loading && !configured

  return (
    <PanelShell
      id="oa-panel-agent"
      label="Agent"
      storageKey="oa-trading-agent-width"
      defaultWidth={400}
    >
      <PanelHeader
        bot={builtin}
        panelOpen={panelView !== null}
        onTogglePanel={() => setPanelView((open) => (open ? null : { tab: 'details', pages: [] }))}
        running={running}
        blocked={blocked}
        waiting={waiting}
        turnTools={turnTools}
        conversationId={conversationId}
        canStartChat={messages.length > 0 || conversationId !== null}
        onOpen={openChat}
        onStartChat={startChat}
      />

      {blocked ? (
        <AgentSetupGate compact reason={engineReason} />
      ) : (
        <ViewHostContext.Provider value={viewHost}>
          <BacktestOnChartContext.Provider value={onChart}>
            <PanelThread
              threadRef={threadRef}
              messages={messages}
              running={running}
              showUsage={showUsage}
              showToolCalls={showToolCalls}
              colorBubble={colorBubble}
              bot={builtin}
              tradingEnabled={tradingEnabled}
              onConfirm={handleConfirm}
              onAnswer={handleAnswer}
              onUndoFreshStart={context.undoFreshStart}
            />
          </BacktestOnChartContext.Provider>

          <div className={cn('shrink-0 space-y-2 border-t px-3 py-2.5', RULE)}>
            {shownError && (
              <Alert variant="destructive" className="py-2">
                <ChromeIcon id="error" size={16} className="size-4" />
                <AlertDescription className="text-xs">{shownError}</AlertDescription>
              </Alert>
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
            {/* Withheld while a turn runs: a chip appearing under a streaming
                answer would move the composer mid-read. */}
            {!running && <ChartChips getChartContext={getChartContext} />}
            <QueuedMessages
              items={waitingMessages.items}
              running={running}
              canSteer={followUps.steers}
              waitsOnCard={followUps.waitsOnCard}
              botName={botName}
              error={waitingMessages.error}
              onRemove={waitingMessages.remove}
              onEdit={followUps.onEdit}
              onSteer={waitingMessages.steer}
              onRestart={waitingMessages.restart}
            />
            <Composer
              onSend={handleSend}
              onStop={handleStop}
              onFollowUp={onFollowUp ? handleFollowUp : undefined}
              steers={followUps.steers}
              followUpDefault={followUps.followUpDefault}
              botName={botName}
              botColor={builtin.color}
              running={running}
              disabled={context.compacting || context.startingFresh}
              onCommand={context.handleCommand}
              contextControl={<ContextRing controls={context} />}
              onShortcut={context.shortcut}
              placeholder={`Ask ${botName} about this chart`}
              modelId={modelId}
              controls={
                <>
                  <ModelPicker
                    value={chatModel}
                    onChange={handleModelChange}
                    effort={effort}
                    onEffortChange={setEffort}
                    disabled={running || moveModel.isPending}
                    pin={pin}
                    follow={{ botName, modelId: builtin.model_id ?? pick }}
                    onManage={() => navigate('/agent/config')}
                  />
                  <ChatCommandLevel conversationId={conversationId} />
                </>
              }
              onCaptureChart={onCaptureChart}
              // An answer's Buy and Sell controls write an order request into
              // this box, so they are offered only while trading is on.
              canOrder={tradingEnabled}
            />
          </div>
        </ViewHostContext.Provider>
      )}
      {panelView !== null ? (
        <BotSidePanel
          bot={builtin}
          builtinName={builtin.name}
          toolkits={botListing.data?.toolkits ?? []}
          surface={BOT_CHAT_SURFACES}
          activeId={conversationId}
          running={running}
          state={running ? 'working' : 'idle'}
          view={panelView}
          onViewChange={setPanelView}
          onClose={() => setPanelView(null)}
          onOpenMemory={setMemoryOf}
          onSelectChat={(id) => void openChat(id, { elsewhere: true })}
          onNewChat={startChat}
          onDeleted={() => setPanelView(null)}
          covers
        />
      ) : null}
      <MemoryPanel
        open={memoryOf !== null}
        bot={memoryOf}
        onOpenChange={(open) => {
          if (!open) setMemoryOf(null)
        }}
      />
    </PanelShell>
  )
}

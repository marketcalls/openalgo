/**
 * The assistant, docked beside the chart.
 *
 * **There is no second chat implementation here.** The thread is
 * `useAgentStream` on `surface: 'chart'`, the turns are the same `Message`
 * component the `/agent` page renders and the box at the bottom is the same
 * `Composer`. What this file adds is the two things a chart panel needs and a
 * page does not: a context read off the terminal, and commands handed back to
 * it. Everything else it inherits, which is the point: a fix to how a tool call
 * or a code artifact renders lands on both surfaces at once.
 *
 * Three behaviours are worth stating, because each has an obvious wrong version:
 *
 * - **The context is read fresh at send time**, never captured at mount.
 *   `getChartContext` is called by the hook inside `send`, so an operator who
 *   loads a symbol, changes the interval and then asks "what do you make of
 *   this" is asking about what is on screen. A context captured when the panel
 *   opened would have the agent confidently analysing the instrument they used
 *   to be looking at.
 *
 * - **A chip fills the composer. It does not send.** They are starting points,
 *   not buttons, and the operator names the instrument or narrows the question
 *   before pressing send. It reuses the same prefill channel the answer's own
 *   controls use, so there is one way text gets into that box.
 *
 * - **Orders pause for approval here, exactly as on `/agent`.** The panel asks
 *   for trading only when the operator's own switch on the config page is on,
 *   and the backend ANDs that with the same switch again, so a session with
 *   trading off still gets no order tool in its schema. When it is on, an order
 *   request pauses the run and the same approval card the chat page renders
 *   appears in this thread; nothing reaches a broker until it is approved.
 *
 * The panel always runs the built-in bot. Its header draws that bot's look and
 * name and opens the same bot panel `/agent` does, over this column, so its
 * look, tools, connectors, skills, journal and memory are changed here too.
 * The bot's own model, when it has an API one, is the panel's until the
 * trader picks another here.
 *
 * A narrow column is the constraint the layout answers to. The header carries
 * no instrument, because the pane toolbar beside it already does; the chips
 * wrap and step aside while a turn runs; and the tool timeline each turn
 * renders is already a single collapsed line before this panel touches it.
 */

import { useQuery } from '@tanstack/react-query'
import { AlertCircle, Inbox as InboxIcon, SquarePen } from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  type AgentModel,
  agentQueryKeys,
  type BuiltinBot,
  type ConversationDetail,
  getSettings,
  listBots,
  listModels,
  type ReasoningEffort,
} from '@/api/agent'
import { AgentSetupGate, useAgentConfigured } from '@/components/agent/AgentSetupGate'
import { BotAvatar } from '@/components/agent/BotAvatar'
import { BotSidePanel } from '@/components/agent/bot-panel/BotSidePanel'
import { Composer, type ComposerTurn } from '@/components/agent/Composer'
import { MemoryPanel } from '@/components/agent/MemoryPanel'
import { Message } from '@/components/agent/Message'
import { ModelPicker } from '@/components/agent/ModelPicker'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { builtinOf } from '@/lib/agent/builtinBot'
import { prefillComposer } from '@/lib/agent/composer'
import { isEngineModel } from '@/lib/agent/engines'
import { INBOX_PATH, inboxLabel, useInbox } from '@/lib/agent/inbox'
import type { MemoryBot } from '@/lib/agent/memory'
import type { PanelView } from '@/lib/agent/panelPages'
import { showStored, useAnsweredElsewhere, useOpenStored } from '@/lib/agent/storedThread'
import type { AgentChartCommand } from '@/lib/agent/stream'
import { useAgentStream } from '@/lib/agent/useAgentStream'
import { useModelChoice } from '@/lib/agent/useModelChoice'
import { usePinNewestQuestion } from '@/lib/agent/useThreadScroll'
import type { ChartContext } from '@/lib/trading/chartContract'
import { cn } from '@/lib/utils'
import { PANEL_HEADER, PanelShell } from './panelShell'

/**
 * The starting prompts, and deliberately four.
 *
 * Each is a thing the agent can actually do on the chart in front of the
 * operator rather than an index of everything it knows, and each is written as
 * the sentence a person would type. `fill` receives the live context so the
 * instrument and the interval are the ones on screen at the moment the chip is
 * pressed, which is also why the labels stay generic: a label naming a symbol
 * would go stale between renders, and the prompt cannot.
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

export interface AgentPanelProps {
  /**
   * The chart as it currently is. Called at send time, so it must read the
   * terminal rather than close over a value.
   */
  getChartContext: () => ChartContext | null
  /** Applied by the terminal. Drawing, and clearing what it drew. */
  onChartCommand: (commands: AgentChartCommand[]) => void
  /**
   * The chart as a PNG, for the composer's "Attach chart screenshot".
   *
   * **This is why that menu item exists here and not on `/agent`.** The chat
   * page has no chart to photograph, and an item that opens a file dialog
   * instead would be lying about what it does. Resolved through the same
   * focused-pane lookup as the context, so the screenshot is of the chart the
   * question is about.
   */
  onCaptureChart?: () => Promise<File | null>
  /** A stored conversation of this panel to open, as the Inbox's link asks; then `onOpened`. */
  openConversation?: number | null
  onOpened?: () => void
}

const ENGINE_ONLY =
  'Engines answer only in the Agent chat. To ask about charts here, add an API model and make it the default.'

const CHART_SURFACE = ['chart'] as const

/** The built-in bot's own model when the panel can run on it: an enabled API model. */
function panelModelOf(bot: BuiltinBot, models: AgentModel[] | undefined): number | null {
  const row = models?.find((model) => model.id === bot.model_id)
  return row?.enabled && !isEngineModel(row) ? row.id : null
}

export function AgentPanel({
  getChartContext,
  onChartCommand,
  onCaptureChart,
  openConversation = null,
  onOpened,
}: AgentPanelProps) {
  const { configured, loading, apiDefault } = useAgentConfigured()
  const threadRef = useRef<HTMLDivElement>(null)
  const waiting = useInbox().view.count

  const bots = useQuery({ queryKey: agentQueryKeys.bots(), queryFn: listBots, staleTime: 30_000 })
  const models = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })
  const builtin = builtinOf(bots.data)
  const [panelView, setPanelView] = useState<PanelView | null>(null)
  const [memoryOf, setMemoryOf] = useState<MemoryBot | null>(null)
  const [chosenChat, setChosenChat] = useState<number | null>(null)

  // The same model as /agent, remembered in this browser, except an engine,
  // which answers only there; the built-in bot's own API model comes first
  // until the trader picks one here. Effort belongs to the question, so it is
  // per turn and not remembered.
  const [remembered, remember, engineSetAside] = useModelChoice({ engines: false })
  const [pickedHere, setPickedHere] = useState(false)
  const botModel = panelModelOf(builtin, models.data)
  const followsBot = botModel !== null && !pickedHere
  const modelId = followsBot ? botModel : remembered
  const chooseModel = useCallback(
    (next: number | null) => {
      setPickedHere(next !== null)
      if (next !== null) remember(next)
    },
    [remember]
  )
  const [effort, setEffort] = useState<ReasoningEffort>('off')
  const engineOnly = configured && !apiDefault && modelId === null

  // The trading switch lives on the config page; the panel only reads it, and
  // shares the cache entry the chat page reads, so both agree.
  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
    staleTime: 30_000,
  })
  const tradingEnabled = settings.data?.data.trading_enabled ?? false
  const showUsage = settings.data?.data.show_usage ?? false

  const {
    messages,
    running,
    error,
    send,
    stop,
    confirm,
    reset,
    conversationId,
    setConversation,
    rejoin,
  } = useAgentStream({
    surface: 'chart',
    modelId,
    reasoningEffort: effort === 'off' ? null : effort,
    // Asking is not the same as getting: the backend ANDs this with the
    // operator's own trading setting, and every order tool pauses the run for
    // the approval card below before anything reaches the broker.
    tradingEnabled,
    getChartContext,
    onChartCommand,
  })

  usePinNewestQuestion(threadRef, messages)

  const reopen = useCallback(
    (id: number, detail: ConversationDetail) => showStored({ setConversation, rejoin }, id, detail),
    [setConversation, rejoin]
  )
  useAnsweredElsewhere({ conversationId, messages, running, reopen })
  const [openError, setOpenError] = useState<string | null>(null)
  useOpenStored(openConversation, reopen, (failure) => {
    setOpenError(failure)
    onOpened?.()
  })
  useOpenStored(chosenChat, reopen, (failure) => {
    setOpenError(failure)
    setChosenChat(null)
  })
  const shownError = error ?? openError

  const handleSend = useCallback(
    (text: string, turn: ComposerTurn) => void send(text, turn),
    [send]
  )
  const handleStop = useCallback(() => void stop(), [stop])
  const handleConfirm = useCallback(
    (decisions: Record<string, boolean>) => void confirm(decisions),
    [confirm]
  )

  return (
    <PanelShell
      id="oa-panel-agent"
      label="Assistant"
      storageKey="oa-trading-agent-width"
      defaultWidth={400}
    >
      {/* Header: what this is, and the way back to an empty thread. Its rule
          lands on the same line as every pane toolbar's.

          It deliberately does not name the instrument. The pane toolbar an inch
          to the left already does, and a second copy here would be one more
          thing to keep in step with a symbol the operator can change at any
          moment without saying anything to the agent. */}
      <div className={PANEL_HEADER}>
        <button
          type="button"
          onClick={() => setPanelView((open) => (open ? null : { tab: 'details', pages: [] }))}
          aria-expanded={panelView !== null}
          title={`About ${builtin.name}`}
          className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1 py-0.5 text-left hover:bg-muted/60"
        >
          <BotAvatar
            color={builtin.color}
            faceColor={builtin.face_color}
            shape={builtin.shape}
            size={20}
            state={running ? 'working' : 'idle'}
          />
          <span className="min-w-0 truncate text-[13px] font-medium">{builtin.name}</span>
        </button>
        <Button
          asChild
          variant="ghost"
          size="sm"
          className="h-8 shrink-0 gap-1 px-2 text-muted-foreground hover:text-foreground"
        >
          <Link to={INBOX_PATH} aria-label={inboxLabel(waiting)} title="Inbox">
            <InboxIcon className="h-4 w-4" aria-hidden />
            {waiting > 0 ? (
              <span className="rounded-full bg-primary px-1.5 text-[11px] font-medium text-primary-foreground">
                {waiting}
              </span>
            ) : null}
          </Link>
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="h-8 w-8 shrink-0 text-muted-foreground hover:text-foreground"
          onClick={reset}
          disabled={running || messages.length === 0}
          aria-label="Start a new conversation"
          title="New conversation"
        >
          <SquarePen className="h-4 w-4" aria-hidden />
        </Button>
      </div>

      {!loading && (!configured || engineOnly) ? (
        <AgentSetupGate compact reason={engineOnly ? ENGINE_ONLY : undefined} />
      ) : (
        <>
          {/* The one scrolling region. Positioned, because the pin reads
              offsetTop against it. */}
          <div
            ref={threadRef}
            className="relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto"
          >
            {messages.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 px-5 text-center">
                <BotAvatar
                  color={builtin.color}
                  faceColor={builtin.face_color}
                  shape={builtin.shape}
                  size={36}
                />
                <p className="text-sm font-medium">Ask {builtin.name} about this chart</p>
                <p className="text-xs leading-relaxed text-muted-foreground">
                  It reads the symbol, interval and bars you are looking at, and it can mark up the
                  chart.{' '}
                  {tradingEnabled
                    ? 'Orders you ask for wait for your approval here before they are placed.'
                    : 'Trading is off in the agent settings, so it places no orders.'}
                </p>
              </div>
            ) : (
              <div className="space-y-5 px-3 py-3">
                {messages.map((message) => (
                  <Message
                    key={message.id}
                    message={message}
                    busy={running}
                    showUsage={showUsage}
                    onConfirm={handleConfirm}
                    mascotColor={builtin.color}
                    mascotFace={builtin.face_color}
                    mascotShape={builtin.shape}
                  />
                ))}
                {/* Lets the newest question reach the top even when the answer
                    under it is a line long. */}
                <div className="h-[40vh]" aria-hidden />
              </div>
            )}
          </div>

          <div className="shrink-0 space-y-2 border-t border-border px-3 py-2.5">
            {shownError && (
              <Alert variant="destructive" className="py-2">
                <AlertCircle className="h-4 w-4" aria-hidden />
                <AlertDescription className="text-xs">{shownError}</AlertDescription>
              </Alert>
            )}
            {engineSetAside && (
              <p className="text-[11px] leading-snug text-muted-foreground">
                The engine picked in the Agent chat answers only there, so this panel uses your
                default model.
              </p>
            )}
            {/* Above the box, and withheld while a turn runs: a chip that
                appeared under a streaming answer would move the composer down
                mid-read for a suggestion that cannot be acted on yet. */}
            {!running && (
              <div className="flex flex-wrap gap-1.5">
                {CHIPS.map((chip) => (
                  <button
                    key={chip.label}
                    type="button"
                    onClick={() => prefillComposer(chip.fill(getChartContext()))}
                    className={cn(
                      'rounded-full border border-border px-2.5 py-1 text-[11px] leading-none',
                      'text-muted-foreground transition-colors hover:bg-accent hover:text-foreground',
                      'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring'
                    )}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>
            )}
            <Composer
              onSend={handleSend}
              onStop={handleStop}
              running={running}
              placeholder="Ask about this chart"
              // The row the picker shows, so the attach control and the turn
              // agree about which model has to read a file or a screenshot.
              modelId={modelId}
              controls={
                <ModelPicker
                  value={followsBot ? null : remembered}
                  onChange={chooseModel}
                  effort={effort}
                  onEffortChange={setEffort}
                  disabled={running}
                  hideEngines
                  follow={
                    botModel === null ? undefined : { botName: builtin.name, modelId: botModel }
                  }
                />
              }
              onCaptureChart={onCaptureChart}
              // An answer's Buy and Sell controls write an order request into
              // this box. Offered only while trading is on: a request the
              // panel can only refuse reads as a route to a trade.
              canOrder={tradingEnabled}
            />
          </div>
        </>
      )}
      {panelView !== null ? (
        <BotSidePanel
          bot={builtin}
          builtinName={builtin.name}
          toolkits={bots.data?.toolkits ?? []}
          surface={CHART_SURFACE}
          activeId={conversationId}
          running={running}
          state={running ? 'working' : 'idle'}
          view={panelView}
          onViewChange={setPanelView}
          onClose={() => setPanelView(null)}
          onOpenMemory={setMemoryOf}
          onSelectChat={setChosenChat}
          onNewChat={reset}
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

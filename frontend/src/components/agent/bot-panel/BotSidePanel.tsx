import { Settings, X } from 'lucide-react'
import { type AnimationEvent, type KeyboardEvent, useId, useRef, useState } from 'react'
import {
  type AgentSurface,
  agentErrorMessage,
  type Bot,
  type BotToolkit,
  type BotValues,
} from '@/api/agent'
import type { MascotBeatCue, MascotState } from '@/lib/agent/mascot/motion'
import { BUILTIN_COLOR } from '@/lib/agent/mascot/palette'
import { type MemoryBot, memoryOwner } from '@/lib/agent/memory'
import {
  PAGE_TITLES,
  PANEL_TABS,
  type PanelPage,
  type PanelTab,
  type PanelView,
} from '@/lib/agent/panelPages'
import { useBotPatch } from '@/lib/agent/useBotPatch'
import { DetailsTab } from './DetailsTab'
import { JournalTab } from './JournalTab'
import { type PanelBot, PanelHero } from './PanelHero'
import { ConnectorsPage, HistoryPage, InstructionsPage, SettingsPage, ToolsPage } from './pages'
import { RoutinesPage } from './RoutinesPage'
import { PageHeader, ROUND_BUTTON } from './rows'

export interface BotSidePanelProps {
  /** Null shows the built-in bot. */
  bot: Bot | null
  builtinName: string
  toolkits: BotToolkit[]
  surface: readonly AgentSurface[]
  activeId: number | null
  /** A turn of this bot is running: its model and reasoning wait for it to end. */
  running: boolean
  state: MascotState
  view: PanelView
  onViewChange: (view: PanelView) => void
  onClose: () => void
  onOpenMemory: (bot: MemoryBot) => void
  onSelectChat: (id: number) => void
  onNewChat: (botId: number | null) => void
  onDeleted: (id: number) => void
}

export function BotSidePanel({
  bot,
  builtinName,
  toolkits,
  surface,
  activeId,
  running,
  state,
  view,
  onViewChange,
  onClose,
  onOpenMemory,
  onSelectChat,
  onNewChat,
  onDeleted,
}: BotSidePanelProps) {
  const [editorOpen, setEditorOpen] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [beat, setBeat] = useState<MascotBeatCue | null>(null)
  const [restored, setRestored] = useState<string | null>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const tabsId = useId()
  const patch = useBotPatch(bot?.id ?? null)
  const { tab, pages: stack } = view
  const page = stack.at(-1) ?? null
  const setStack = (pages: PanelPage[]) => onViewChange({ ...view, pages })
  const name = bot?.name ?? builtinName
  const shown: PanelBot = bot ?? {
    id: null,
    name: builtinName,
    description: null,
    color: BUILTIN_COLOR,
    face_color: null,
    shape: null,
  }
  const self: MemoryBot = {
    id: bot?.id ?? null,
    name,
    color: shown.color,
    face_color: shown.face_color,
    shape: shown.shape,
  }

  const save = (values: BotValues) => {
    patch.mutate(values)
    if ('color' in values || 'face_color' in values || 'shape' in values) {
      setBeat((last) => ({ kind: 'customize', nonce: (last?.nonce ?? 0) + 1 }))
    }
  }
  const toTop = () => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0
  }
  const open = (next: PanelPage, draft: string | null = null) => {
    setStack([...stack, next])
    setRestored(draft)
    setEditorOpen(false)
    patch.reset()
    toTop()
  }
  const restore = (text: string) => open('instructions', text)
  const back = () => {
    setStack(stack.slice(0, -1))
    patch.reset()
    toTop()
  }
  const close = () => {
    if (motionReduced()) onClose()
    else setLeaving(true)
  }
  const leaveForChat = () => {
    if (coversChat()) close()
  }

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return
    if (editorOpen) setEditorOpen(false)
    else if (stack.length > 0) back()
    else return
    event.preventDefault()
    event.stopPropagation()
  }
  const onAnimationEnd = (event: AnimationEvent<HTMLElement>) => {
    if (leaving && event.target === event.currentTarget) onClose()
  }

  const backLabel = stack.length > 1 ? PAGE_TITLES[stack[stack.length - 2]] : 'Details'

  return (
    <aside
      aria-label={name}
      data-leaving={leaving || undefined}
      onKeyDown={onKeyDown}
      onAnimationEnd={onAnimationEnd}
      className="side-panel absolute inset-0 z-40 flex h-full min-w-0 flex-col bg-background md:static md:z-auto md:w-[var(--side-panel-w)] md:shrink-0 md:border-l md:border-foreground/[0.08]"
    >
      <div className="flex h-[50px] shrink-0 items-start justify-end gap-2.5 px-[13px] pt-[13px]">
        {bot ? (
          <button
            type="button"
            aria-label="Settings"
            title="Settings"
            aria-current={page === 'settings' ? 'page' : undefined}
            onClick={() => setStack(['settings'])}
            className={ROUND_BUTTON}
          >
            <Settings size={16} className="pointer-events-none" aria-hidden />
          </button>
        ) : null}
        <button type="button" aria-label="Close" onClick={close} className={ROUND_BUTTON}>
          <X size={16} className="pointer-events-none" aria-hidden />
        </button>
      </div>

      <div ref={bodyRef} className="relative min-h-0 flex-1 overflow-y-auto px-4 pb-7">
        {!opensPage(page, bot) ? (
          <>
            <PanelHero
              bot={shown}
              state={state}
              beat={beat}
              editorOpen={editorOpen}
              onToggleEditor={() => setEditorOpen((current) => !current)}
              onPatch={save}
            />
            <SaveError
              error={patch.error}
              className="mx-3.5 mt-3 text-center text-[12px] text-destructive"
            />
            <PanelTabs
              id={tabsId}
              tab={tab}
              onChange={(next) => onViewChange({ tab: next, pages: [] })}
            />
            <div role="tabpanel" id={`${tabsId}-${tab}`} aria-labelledby={`${tabsId}-tab-${tab}`}>
              {tab === 'journal' ? (
                <JournalTab key={memoryOwner(self)} bot={self} onOpenChat={leaveForChat} />
              ) : (
                <DetailsTab
                  bot={bot}
                  surface={surface}
                  activeId={activeId}
                  locked={running}
                  onPatch={save}
                  onOpen={open}
                  onOpenMemory={() => onOpenMemory(self)}
                  onSelectChat={(id) => {
                    onSelectChat(id)
                    leaveForChat()
                  }}
                  onNewChat={() => onNewChat(bot?.id ?? null)}
                />
              )}
            </div>
          </>
        ) : (
          <div data-panel-page={page}>
            <PageHeader back={backLabel} title={PAGE_TITLES[page]} onBack={back} />
            <SaveError error={patch.error} className="mb-3 text-[12px] text-destructive" />
            <PageBody
              page={page}
              bot={bot}
              builtinName={builtinName}
              color={shown.color}
              toolkits={toolkits}
              restored={restored}
              onPatch={save}
              onOpen={open}
              onRestore={restore}
              onDeleted={onDeleted}
              onOpenChat={onSelectChat}
            />
          </div>
        )}
      </div>
    </aside>
  )
}

interface PanelTabsProps {
  id: string
  tab: PanelTab
  onChange: (tab: PanelTab) => void
}

function PanelTabs({ id, tab, onChange }: PanelTabsProps) {
  const step = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    const at = PANEL_TABS.findIndex((entry) => entry.tab === tab)
    const next =
      PANEL_TABS[
        (at + (event.key === 'ArrowRight' ? 1 : -1) + PANEL_TABS.length) % PANEL_TABS.length
      ]
    event.preventDefault()
    onChange(next.tab)
    document.getElementById(`${id}-tab-${next.tab}`)?.focus()
  }
  return (
    <div
      role="tablist"
      aria-label="Bot"
      onKeyDown={step}
      className="mx-0.5 mt-4 flex gap-1 rounded-lg bg-foreground/[0.04] p-0.5"
    >
      {PANEL_TABS.map((entry) => (
        <button
          key={entry.tab}
          id={`${id}-tab-${entry.tab}`}
          type="button"
          role="tab"
          aria-selected={entry.tab === tab}
          aria-controls={`${id}-${entry.tab}`}
          tabIndex={entry.tab === tab ? 0 : -1}
          onClick={() => onChange(entry.tab)}
          className="h-7 flex-1 rounded-md text-[13px] font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring aria-selected:bg-background aria-selected:text-foreground aria-selected:shadow-[0_1px_2px_rgb(0_0_0/0.08)]"
        >
          {entry.label}
        </button>
      ))}
    </div>
  )
}

function SaveError({ error, className }: { error: Error | null; className: string }) {
  if (!error) return null
  return (
    <p role="alert" className={className}>
      {agentErrorMessage(error, 'Could not save that change')}
    </p>
  )
}

/** A page is open, and it is one this bot has: the built-in bot has only its routines. */
function opensPage(page: PanelPage | null, bot: Bot | null): page is PanelPage {
  return page !== null && (bot !== null || page === 'routines')
}

interface PageBodyProps {
  page: PanelPage
  bot: Bot | null
  builtinName: string
  color: string | null
  toolkits: BotToolkit[]
  restored: string | null
  onPatch: (values: BotValues) => void
  onOpen: (page: PanelPage) => void
  onRestore: (text: string) => void
  onDeleted: (id: number) => void
  onOpenChat: (id: number) => void
}

function PageBody(props: PageBodyProps) {
  const { page, bot, builtinName, toolkits, restored, onPatch, onOpen, onRestore, onDeleted } =
    props
  if (page === 'routines') {
    return (
      <RoutinesPage
        bot={bot?.id ?? 'builtin'}
        botName={bot?.name ?? builtinName}
        color={props.color}
        onOpenChat={props.onOpenChat}
      />
    )
  }
  if (bot === null) return null
  switch (page) {
    case 'settings':
      return (
        <SettingsPage bot={bot} builtinName={builtinName} onOpen={onOpen} onDeleted={onDeleted} />
      )
    case 'instructions':
      return <InstructionsPage bot={bot} restored={restored} onPatch={onPatch} />
    case 'tools':
      return <ToolsPage bot={bot} toolkits={toolkits} onPatch={onPatch} />
    case 'connectors':
      return <ConnectorsPage bot={bot} onPatch={onPatch} />
    case 'history':
      return <HistoryPage bot={bot} onRestore={onRestore} />
  }
}

/** Under the md breakpoint the panel covers the chat instead of sitting beside it. */
function coversChat(): boolean {
  return window.matchMedia?.('(max-width: 767px)').matches === true
}

function motionReduced(): boolean {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
}

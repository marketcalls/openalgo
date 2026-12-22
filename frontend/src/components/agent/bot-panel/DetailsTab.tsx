import { useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  Brain,
  ChevronDown,
  FileText,
  MessageSquare,
  NotebookPen,
  Repeat2,
  Server,
  ShieldCheck,
  Sparkles,
  SquarePen,
  SquareTerminal,
  Wrench,
} from 'lucide-react'
import { useNavigate } from 'react-router'
import {
  type AgentSurface,
  type AnyBot,
  agentQueryKeys,
  type BotRef,
  type BotValues,
  botRef,
  type ListConversationsParams,
  listConversations,
  type ReasoningEffort,
} from '@/api/agent'
import { commandQueryKeys, getCommandSettings } from '@/api/agentCommands'
import { getSkillSwitches, skillQueryKeys } from '@/api/agentSkills'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { automationsPath } from '@/lib/agent/automations'
import { type CommandLevel, levelLabel } from '@/lib/agent/commands'
import type { PanelPage } from '@/lib/agent/panelPages'
import { formatRelative } from '@/lib/agent/relativeTime'
import { useRoutinesOn } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { ModelPicker } from '../ModelPicker'
import { TradingTag } from '../TradingTag'
import { NavRow, PANEL_ACTION, ROW, RowIcon, SectionLabel, SwitchRow } from './rows'

const SHOWN_CHATS = 5

const OWN = 'own'
const EFFORTS: { value: ReasoningEffort | null; label: string; hint: string }[] = [
  { value: null, label: "Model's own", hint: 'Whatever the model is set to' },
  { value: 'low', label: 'Low', hint: 'Quick answers' },
  { value: 'medium', label: 'Medium', hint: 'Thinks a little first' },
  { value: 'high', label: 'High', hint: 'Thinks longest, for hard questions' },
]

interface DetailsTabProps {
  bot: AnyBot
  surface: readonly AgentSurface[]
  activeId: number | null
  locked: boolean
  onPatch: (values: BotValues) => void
  onOpen: (page: PanelPage) => void
  onOpenMemory: () => void
  onSelectChat: (id: number) => void
  onNewChat: () => void
}

export function DetailsTab({
  bot,
  surface,
  activeId,
  locked,
  onPatch,
  onOpen,
  onOpenMemory,
  onSelectChat,
  onNewChat,
}: DetailsTabProps) {
  return (
    <div data-panel-tab="details">
      <ModelSection bot={bot} locked={locked} onPatch={onPatch} />

      <SectionLabel>What it keeps</SectionLabel>
      <NavRow
        flat
        icon={Brain}
        title="Memory"
        hint="Notes and skills every chat with it reads"
        onClick={onOpenMemory}
      />
      <NavRow
        flat
        icon={FileText}
        title="Instructions"
        hint={bot.instructions ? firstLine(bot.instructions) : 'None yet'}
        onClick={() => onOpen('instructions')}
      />
      <AutomationsRow bot={botRef(bot)} />
      <SkillsRow owner={botRef(bot)} onOpen={() => onOpen('skills')} />

      <SectionLabel>What it may do</SectionLabel>
      <NavRow
        flat
        icon={Wrench}
        title="Tools"
        value={scopeValue(bot.toolkits)}
        onClick={() => onOpen('tools')}
      />
      <NavRow
        flat
        icon={Server}
        title="Connectors"
        value={scopeValue(bot.connectors)}
        onClick={() => onOpen('connectors')}
      />
      <ApprovalsRow owner={botRef(bot)} onOpen={() => onOpen('approvals')} />
      <CommandsRow owner={botRef(bot)} onOpen={() => onOpen('commands')} />
      <SwitchRow
        flat
        icon={ShieldCheck}
        title="May place orders"
        hint="Every order still asks you first"
        checked={bot.may_trade}
        color={bot.color}
        onChange={(may_trade) => onPatch({ may_trade })}
      />
      <SwitchRow
        flat
        icon={NotebookPen}
        title="Trade on paper"
        hint="Orders and account reads use the sandbox"
        checked={bot.paper}
        color={bot.color}
        onChange={(paper) => onPatch({ paper })}
      />

      <Conversations
        bot={botRef(bot)}
        surface={surface}
        activeId={activeId}
        onSelect={onSelectChat}
        onNewChat={onNewChat}
      />
    </div>
  )
}

function SkillsRow({ owner, onOpen }: { owner: BotRef; onOpen: () => void }) {
  const listing = useQuery({
    queryKey: skillQueryKeys.switches(owner),
    queryFn: () => getSkillSwitches(owner),
  })
  const on = listing.data?.skills.filter((skill) => skill.on).length
  return (
    <NavRow
      flat
      icon={BookOpen}
      title="Skills"
      hint="Guides it reads for a kind of task"
      value={on === undefined ? undefined : on > 0 ? `${on} on` : 'None on'}
      onClick={onOpen}
    />
  )
}

function AutomationsRow({ bot }: { bot: BotRef }) {
  const on = useRoutinesOn(bot)
  const navigate = useNavigate()
  return (
    <NavRow
      flat
      icon={Repeat2}
      title="Automations"
      hint="Tasks it does on a schedule or when called"
      value={on === null ? undefined : on > 0 ? `${on} on` : 'None'}
      onClick={() => navigate(automationsPath(bot))}
    />
  )
}

function ApprovalsRow({ owner, onOpen }: { owner: BotRef; onOpen: () => void }) {
  const settings = useQuery({
    queryKey: commandQueryKeys.settings(owner),
    queryFn: () => getCommandSettings(owner),
    staleTime: 30_000,
  })
  return (
    <NavRow
      flat
      icon={ShieldCheck}
      title="Approval level"
      hint="What it may do without asking you"
      value={settings.data?.approval_label}
      onClick={onOpen}
    />
  )
}

function CommandsRow({ owner, onOpen }: { owner: BotRef; onOpen: () => void }) {
  const settings = useQuery({
    queryKey: commandQueryKeys.settings(owner),
    queryFn: () => getCommandSettings(owner),
    staleTime: 30_000,
  })
  const value = settings.data ? commandsValue(settings.data.on, settings.data.level) : undefined
  return (
    <NavRow
      flat
      icon={SquareTerminal}
      title="Commands"
      hint="Runs commands on this computer"
      value={value}
      onClick={onOpen}
    />
  )
}

function commandsValue(on: boolean, level: CommandLevel): string {
  return on ? levelLabel(level) : 'Off'
}

function ModelSection({
  bot,
  locked,
  onPatch,
}: {
  bot: AnyBot
  locked: boolean
  onPatch: (values: BotValues) => void
}) {
  const lockedHint = locked ? "Stop this bot's turn before changing its model" : undefined
  return (
    <section className="pt-2">
      <div className={cn(ROW, 'rounded-lg')} title={lockedHint}>
        <RowLabel title="Model" />
        <ModelPicker
          value={bot.model_id}
          onChange={(model_id) => onPatch({ model_id })}
          disabled={locked}
          variant="row"
          scope="bot"
          className="-mr-1.5 ml-auto max-w-[62%]"
        />
      </div>
      <div className={cn(ROW, 'rounded-lg')} title={lockedHint}>
        <RowLabel title="Reasoning" />
        <EffortMenu
          value={bot.reasoning_effort}
          disabled={locked}
          onChange={(reasoning_effort) => onPatch({ reasoning_effort })}
        />
      </div>
    </section>
  )
}

interface EffortMenuProps {
  value: ReasoningEffort | null
  disabled: boolean
  onChange: (value: ReasoningEffort | null) => void
}

function EffortMenu({ value, disabled, onChange }: EffortMenuProps) {
  const current = EFFORTS.find((item) => item.value === value) ?? EFFORTS[0]
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        disabled={disabled}
        aria-label={`Reasoning ${current.label}. Change`}
        className="group -mr-1.5 ml-auto flex h-7 min-w-0 items-center gap-1 rounded-md px-1.5 text-[13px] text-muted-foreground hover:bg-foreground/[0.05] disabled:opacity-50"
      >
        <span className="truncate">{current.label}</span>
        <ChevronDown
          size={14}
          aria-hidden
          className="chevron-turn shrink-0 opacity-60 group-data-[state=open]:rotate-180"
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuRadioGroup
          value={value ?? OWN}
          onValueChange={(next) => onChange(next === OWN ? null : (next as ReasoningEffort))}
        >
          {EFFORTS.map((item) => (
            <DropdownMenuRadioItem
              key={item.label}
              value={item.value ?? OWN}
              className="items-start"
            >
              <span className="flex flex-col">
                <span className="text-[13px]">{item.label}</span>
                <span className="text-[12px] text-muted-foreground">{item.hint}</span>
              </span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** A row's icon and title that keep their width beside a control. */
function RowLabel({ title }: { title: string }) {
  return (
    <span className="flex shrink-0 items-center gap-2.5">
      <RowIcon icon={Sparkles} />
      <span className="text-[14px] font-medium">{title}</span>
    </span>
  )
}

interface ConversationsProps {
  bot: BotRef
  surface: readonly AgentSurface[]
  activeId: number | null
  onSelect: (id: number) => void
  onNewChat: () => void
}

function Conversations({ bot, surface, activeId, onSelect, onNewChat }: ConversationsProps) {
  const params: ListConversationsParams = { surface: [...surface], bot_id: bot }
  const chats = useQuery({
    queryKey: agentQueryKeys.conversations(params),
    queryFn: () => listConversations(params),
    staleTime: 15_000,
  })
  const shown = (chats.data ?? []).slice(0, SHOWN_CHATS)

  return (
    <>
      <SectionLabel>Conversations</SectionLabel>
      <button type="button" onClick={onNewChat} className={cn(PANEL_ACTION, 'w-full')}>
        <SquarePen size={15} aria-hidden className="shrink-0 text-muted-foreground" />
        <span className="truncate">New chat</span>
      </button>
      {shown.length > 0 ? (
        <ul aria-label="Conversations" className="mt-2 flex flex-col gap-px">
          {shown.map((chat) => (
            <li key={chat.id}>
              <button
                type="button"
                onClick={() => onSelect(chat.id)}
                aria-current={chat.id === activeId ? 'page' : undefined}
                className={cn(
                  'flex h-9 w-full min-w-0 items-center gap-2.5 rounded-lg px-3.5 text-left transition-colors hover:bg-foreground/[0.04]',
                  chat.id === activeId && 'bg-foreground/[0.06]'
                )}
              >
                <MessageSquare size={15} aria-hidden className="shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate text-[14px]">
                  {chat.title || 'New chat'}
                </span>
                <TradingTag conversation={chat} />
                <span className="shrink-0 text-[12px] text-muted-foreground">
                  {formatRelative(chat.updated_at)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  )
}

function scopeValue(keys: string[] | null): string {
  if (keys === null) return 'All'
  if (keys.length === 0) return 'None'
  return `${keys.length} chosen`
}

function firstLine(text: string): string {
  return text.split('\n', 1)[0] ?? ''
}

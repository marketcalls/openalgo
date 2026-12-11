import { CalendarClock, ChevronDown, Plus } from 'lucide-react'
import { type ReactNode, useState, useSyncExternalStore } from 'react'
import type { Routine, RoutineBotRef, RoutineScope } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { EmptyState } from '@/components/ui/empty-state'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  type UseAutomationSwitchesResult,
  useAutomationSwitches,
} from '@/lib/agent/automationSwitches'
import { automationCount, botOfRoutine, groupByBot, ordered } from '@/lib/agent/automations'
import { useRoutineCounts, useRoutines } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { BotAvatar } from '../BotAvatar'
import { AutomationEditor } from './AutomationEditor'
import { AutomationList, type AutomationRowActions } from './AutomationList'
import { AutomationPanel } from './AutomationPanel'
import { BotAutomationsSwitch, PauseAllButton, PausedNotice } from './AutomationSwitches'
import { AutomationsCalendar } from './AutomationsCalendar'
import { LimitWarnings } from './LimitWarnings'
import { WatchesAndCheckBacks } from './WatchesAndCheckBacks'

const WIDE = '(min-width: 1024px)'
const LOADING_ROWS = 3
const ALL_BOTS = 'All bots'
const UNNAMED_BOT = 'This bot'
const UNLISTED_BOT = 'Another bot'
const ASK_EXAMPLE = '"every weekday at 9:20, check my positions"'

type View = 'list' | 'calendar'

/** Whether the panel fits beside the list rather than over it. */
function useWide(): boolean {
  return useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia?.(WIDE)
      query?.addEventListener?.('change', changed)
      return () => query?.removeEventListener?.('change', changed)
    },
    () => window.matchMedia?.(WIDE).matches === true
  )
}

export interface BotChoice {
  ref: RoutineBotRef
  name: string
  color?: string | null
  faceColor?: 'white' | 'black' | null
  shape?: string | null
  /** An archived bot names its automations but is offered for none. */
  archived?: boolean
}

interface AutomationsPageProps {
  /** The bot whose automations show, or `all` for every bot's, grouped by bot. */
  bot: RoutineScope
  bots: readonly BotChoice[]
  /** The routine whose card opens with the page, as its address asks. */
  openRoutine?: number | null
  onChangeBot: (bot: RoutineScope) => void
  onOpenChat: (conversationId: number) => void
}

interface ShownAddress {
  id: number
  address: string
}

interface Editing {
  routine: Routine | null
  bot: RoutineBotRef
}

type Routines = ReturnType<typeof useRoutines>

function nameOf(bots: readonly BotChoice[], ref: RoutineBotRef): string {
  return bots.find((choice) => choice.ref === ref)?.name ?? UNNAMED_BOT
}

/** A bot's automations, or every bot's: schedules, webhooks and events as a list or a week, each opening its card. */
export function AutomationsPage({
  bot,
  bots,
  openRoutine = null,
  onChangeBot,
  onOpenChat,
}: AutomationsPageProps) {
  const routines = useRoutines(bot)
  const switches = useAutomationSwitches(bot)
  const wide = useWide()
  const [view, setView] = useState<View>('list')
  const [openId, setOpenId] = useState<number | null>(openRoutine)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [shown, setShown] = useState<ShownAddress | null>(null)
  const listed = ordered(routines.items)
  const open = listed.find((routine) => routine.id === openId) ?? null
  const empty = !routines.loading && !routines.listError && listed.length === 0
  const add = (ref: RoutineBotRef) => setEditing({ routine: null, bot: ref })
  const edit = (routine: Routine) => setEditing({ routine, bot: botOfRoutine(routine) })
  const actions: AutomationRowActions = {
    onRun: (routine) => routines.runNow(routine, () => undefined),
    onEdit: edit,
    onDelete: (routine) =>
      routines.remove(routine, () =>
        setOpenId((current) => (current === routine.id ? null : current))
      ),
  }

  const saved = (routine: Routine) => {
    setEditing(null)
    setOpenId(routine.id)
    if (routine.address) setShown({ id: routine.id, address: routine.address })
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Toolbar
        bot={bot}
        bots={bots}
        view={view}
        adding={!empty}
        switches={switches}
        onChangeBot={onChangeBot}
        onView={setView}
        onAdd={add}
      />
      <div className="flex min-h-0 flex-1">
        <div className="min-h-0 min-w-0 flex-1 overflow-y-auto">
          <div
            className={cn(
              'mx-auto w-full space-y-4 p-4 md:p-6',
              view === 'list' ? 'max-w-3xl' : 'max-w-6xl'
            )}
          >
            <PausedNotice
              bot={bot}
              name={bot === 'all' ? ALL_BOTS : nameOf(bots, bot)}
              switches={switches}
            />
            <LimitWarnings routines={listed} onEdit={edit} />
            <Body
              bot={bot}
              bots={bots}
              view={view}
              routines={routines}
              switches={switches}
              listed={listed}
              openId={openId}
              empty={empty}
              actions={actions}
              onOpen={(routine) => setOpenId(routine.id)}
              onAdd={add}
              onChangeBot={onChangeBot}
            />
            <WatchesAndCheckBacks
              bot={bot}
              nameOf={(ref) => nameOf(bots, ref)}
              onOpenChat={onOpenChat}
            />
            <p className="text-sm text-muted-foreground">
              {bot === 'all'
                ? `Or ask a bot in a chat: ${ASK_EXAMPLE}.`
                : `Or ask ${nameOf(bots, bot)} in a chat: ${ASK_EXAMPLE}.`}
            </p>
          </div>
        </div>
        {open ? (
          <PanelFrame wide={wide} routine={open} onClose={() => setOpenId(null)}>
            <OpenAutomation
              routine={open}
              routines={routines}
              address={shown?.id === open.id ? shown.address : null}
              closable={wide}
              onShowAddress={(address) => setShown(address ? { id: open.id, address } : null)}
              onClose={() => setOpenId(null)}
              onEdit={() => edit(open)}
              onOpenChat={onOpenChat}
            />
          </PanelFrame>
        ) : null}
      </div>
      {editing ? (
        <AutomationEditor
          routine={editing.routine}
          botName={nameOf(bots, editing.bot)}
          saving={routines.saving}
          onSave={(values, onError) =>
            routines.save(
              editing.routine ? { routine: editing.routine } : { bot: editing.bot },
              values,
              { onSaved: saved, onError }
            )
          }
          onClose={() => setEditing(null)}
        />
      ) : null}
    </div>
  )
}

interface PanelFrameProps {
  wide: boolean
  routine: Routine
  onClose: () => void
  children: ReactNode
}

/** Beside the list on a wide screen, over it as a sheet on a narrow one. */
function PanelFrame({ wide, routine, onClose, children }: PanelFrameProps) {
  if (wide) {
    return (
      <aside aria-label="Automation" className="w-96 shrink-0 border-l bg-background">
        {children}
      </aside>
    )
  }
  return (
    <Sheet open onOpenChange={(next) => (next ? null : onClose())}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-md">
        <SheetHeader className="sr-only">
          <SheetTitle>{routine.name}</SheetTitle>
          <SheetDescription>{routine.described}</SheetDescription>
        </SheetHeader>
        {children}
      </SheetContent>
    </Sheet>
  )
}

interface OpenAutomationProps {
  routine: Routine
  routines: Routines
  address: string | null
  closable: boolean
  onShowAddress: (address: string | null) => void
  onClose: () => void
  onEdit: () => void
  onOpenChat: (conversationId: number) => void
}

function OpenAutomation({
  routine,
  routines,
  address,
  closable,
  onShowAddress,
  onClose,
  onEdit,
  onOpenChat,
}: OpenAutomationProps) {
  return (
    <AutomationPanel
      routine={routine}
      address={address}
      onAddressDone={() => onShowAddress(null)}
      onClose={closable ? onClose : undefined}
      on={routines.switchOf(routine)}
      switching={routines.switching(routine)}
      starting={routines.running === routine.id}
      undoing={routines.undoing === routine.id}
      replacing={routines.replacing === routine.id}
      refusal={routines.refusals[routine.id] ?? null}
      onRun={() => routines.runNow(routine, () => undefined)}
      onToggle={(enabled) => routines.setEnabled(routine, enabled)}
      onEdit={onEdit}
      onUndo={() => routines.undo(routine)}
      onDelete={() => routines.remove(routine, onClose)}
      onReplaceAddress={() => routines.replaceAddress(routine, onShowAddress)}
      onOpenChat={onOpenChat}
    />
  )
}

interface ToolbarProps {
  bot: RoutineScope
  bots: readonly BotChoice[]
  view: View
  adding: boolean
  switches: UseAutomationSwitchesResult
  onChangeBot: (bot: RoutineScope) => void
  onView: (view: View) => void
  onAdd: (bot: RoutineBotRef) => void
}

function Toolbar({ bot, bots, view, adding, switches, onChangeBot, onView, onAdd }: ToolbarProps) {
  const shown = bots.filter((choice) => !choice.archived || choice.ref === bot)
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2 md:px-6">
      <Select
        value={String(bot)}
        onValueChange={(value) => {
          if (value === 'all') {
            onChangeBot('all')
            return
          }
          const chosen = bots.find((choice) => String(choice.ref) === value)
          if (chosen) onChangeBot(chosen.ref)
        }}
      >
        <SelectTrigger size="sm" aria-label="Bot" className="w-48">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">{ALL_BOTS}</SelectItem>
          {shown.map((choice) => (
            <SelectItem key={String(choice.ref)} value={String(choice.ref)}>
              {choice.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Tabs
        value={view}
        onValueChange={(value) => onView(value === 'calendar' ? 'calendar' : 'list')}
      >
        <TabsList aria-label="Show as">
          <TabsTrigger value="list">List</TabsTrigger>
          <TabsTrigger value="calendar">Calendar</TabsTrigger>
        </TabsList>
      </Tabs>
      {bot === 'all' ? (
        <PauseAllButton switches={switches} />
      ) : (
        <BotAutomationsSwitch bot={bot} name={nameOf(bots, bot)} switches={switches} />
      )}
      {adding ? (
        <NewAutomation bot={bot} bots={bots} className="ml-auto" size="sm" onAdd={onAdd} />
      ) : null}
    </div>
  )
}

interface NewAutomationProps {
  bot: RoutineScope
  bots: readonly BotChoice[]
  onAdd: (bot: RoutineBotRef) => void
  size?: 'sm' | 'default'
  className?: string
}

/** New automation for the bot shown, or a menu of the bots to make it for when every bot shows. */
function NewAutomation({ bot, bots, onAdd, size = 'default', className }: NewAutomationProps) {
  if (bot !== 'all') {
    return (
      <Button type="button" size={size} className={className} onClick={() => onAdd(bot)}>
        <Plus aria-hidden />
        New automation
      </Button>
    )
  }
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button type="button" size={size} className={className}>
          <Plus aria-hidden />
          New automation
          <ChevronDown aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-[180px]">
        <DropdownMenuLabel>For which bot?</DropdownMenuLabel>
        {bots
          .filter((choice) => !choice.archived)
          .map((choice) => (
            <DropdownMenuItem key={String(choice.ref)} onSelect={() => onAdd(choice.ref)}>
              <BotAvatar
                color={choice.color}
                faceColor={choice.faceColor}
                shape={choice.shape}
                size={18}
              />
              {choice.name}
            </DropdownMenuItem>
          ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface BodyProps {
  bot: RoutineScope
  bots: readonly BotChoice[]
  view: View
  routines: Routines
  switches: UseAutomationSwitchesResult
  listed: Routine[]
  openId: number | null
  empty: boolean
  actions: AutomationRowActions
  onOpen: (routine: Routine) => void
  onAdd: (bot: RoutineBotRef) => void
  onChangeBot: (bot: RoutineScope) => void
}

function Body(props: BodyProps) {
  const { bot, bots, view, routines, listed, empty, onAdd } = props
  if (routines.listError) {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-wrap items-center gap-4">
          <span className="min-w-0 flex-1">{`${routines.listError}. Check that OpenAlgo is running, then try again.`}</span>
          <Button type="button" size="sm" variant="outline" onClick={routines.retry}>
            Retry
          </Button>
        </AlertDescription>
      </Alert>
    )
  }
  if (routines.loading) {
    return (
      <output className="block space-y-2">
        <span className="sr-only">Loading automations</span>
        {Array.from({ length: LOADING_ROWS }, (_, index) => (
          <Skeleton key={`row-${index}`} className="h-16 w-full" />
        ))}
      </output>
    )
  }
  if (empty) {
    const doer = bot === 'all' ? 'your bots do' : `${nameOf(bots, bot)} does`
    return (
      <EmptyState
        icon={CalendarClock}
        title="No automations yet"
        description={`Tasks ${doer} on a schedule, when a webhook is called or when something happens to your orders. Each run opens a new chat.`}
        action={
          <div className="mt-4 flex flex-col items-center gap-3">
            <NewAutomation bot={bot} bots={bots} onAdd={onAdd} />
            {bot === 'all' ? null : (
              <OtherBotsAutomations bot={bot} bots={bots} onChangeBot={props.onChangeBot} />
            )}
          </div>
        }
      />
    )
  }
  if (view === 'calendar')
    return <AutomationsCalendar bot={bot} routines={listed} onOpen={props.onOpen} />
  const rows = {
    listed,
    hooks: routines,
    openId: props.openId,
    actions: props.actions,
    onOpen: props.onOpen,
  }
  if (bot === 'all') return <GroupedByBot {...rows} bots={bots} switches={props.switches} />
  return <Rows {...rows} />
}

interface RowsProps {
  listed: readonly Routine[]
  hooks: Routines
  openId: number | null
  actions: AutomationRowActions
  onOpen: (routine: Routine) => void
  label?: string
}

function Rows({ listed, hooks, openId, actions, onOpen, label }: RowsProps) {
  return (
    <AutomationList
      routines={listed}
      label={label}
      openId={openId}
      refusals={hooks.refusals}
      switchOf={hooks.switchOf}
      switching={hooks.switching}
      onOpen={onOpen}
      onToggle={hooks.setEnabled}
      {...actions}
    />
  )
}

/** Every bot's automations, each bot's under its name and mascot, in the sidebar's order. */
function GroupedByBot({
  bots,
  switches,
  ...rows
}: Omit<RowsProps, 'label'> & {
  bots: readonly BotChoice[]
  switches: UseAutomationSwitchesResult
}) {
  const groups = groupByBot(
    rows.listed,
    bots.map((choice) => choice.ref)
  )
  return (
    <div className="space-y-6">
      {groups.map(({ bot, routines }) => {
        const choice = bots.find((each) => each.ref === bot)
        const name = choice?.name ?? UNLISTED_BOT
        return (
          <section key={String(bot)} aria-label={name} className="space-y-2">
            <div className="flex min-w-0 items-center gap-2">
              <h2 className="flex min-w-0 flex-1 items-center gap-2 text-sm font-medium">
                <BotAvatar
                  color={choice?.color}
                  faceColor={choice?.faceColor}
                  shape={choice?.shape}
                  size={22}
                />
                <span className="truncate">{name}</span>
                <span className="shrink-0 text-xs font-normal text-muted-foreground">
                  {automationCount(routines.length)}
                </span>
              </h2>
              <BotAutomationsSwitch bot={bot} name={name} switches={switches} />
            </div>
            <Rows {...rows} listed={routines} label={`${name}'s automations`} />
          </section>
        )
      })}
    </div>
  )
}

interface OtherBotsProps {
  bot: RoutineBotRef
  bots: readonly BotChoice[]
  onChangeBot: (bot: RoutineScope) => void
}

/** Which other bots have automations, each opening its own, when the bot shown has none. */
function OtherBotsAutomations({ bot, bots, onChangeBot }: OtherBotsProps) {
  const counts = useRoutineCounts(true)
  const others = bots.filter((choice) => choice.ref !== bot && (counts?.get(choice.ref) ?? 0) > 0)
  if (others.length === 0) return null
  return (
    <ul aria-label="Other bots' automations" className="space-y-1 text-sm">
      {others.map((choice) => (
        <li key={String(choice.ref)}>
          <Button
            type="button"
            variant="link"
            className="h-auto p-0"
            onClick={() => onChangeBot(choice.ref)}
          >
            {`${choice.name} has ${automationCount(counts?.get(choice.ref) ?? 0)}`}
          </Button>
        </li>
      ))}
    </ul>
  )
}

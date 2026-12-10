import { CalendarClock, Plus } from 'lucide-react'
import { type ReactNode, useState, useSyncExternalStore } from 'react'
import type { Routine, RoutineBotRef } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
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
import { ordered } from '@/lib/agent/automations'
import { useRoutines } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { AutomationEditor } from './AutomationEditor'
import { AutomationList } from './AutomationList'
import { AutomationPanel } from './AutomationPanel'
import { AutomationsCalendar } from './AutomationsCalendar'
import { LimitWarnings } from './LimitWarnings'

const WIDE = '(min-width: 1024px)'
const LOADING_ROWS = 3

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
}

interface AutomationsPageProps {
  bot: RoutineBotRef
  bots: readonly BotChoice[]
  onChangeBot: (bot: RoutineBotRef) => void
  onOpenChat: (conversationId: number) => void
}

interface ShownAddress {
  id: number
  address: string
}

interface Editing {
  routine: Routine | null
}

type Routines = ReturnType<typeof useRoutines>

/** A bot's automations: its schedules, webhooks and events as a list or a week, each opening its card. */
export function AutomationsPage({ bot, bots, onChangeBot, onOpenChat }: AutomationsPageProps) {
  const routines = useRoutines(bot)
  const wide = useWide()
  const [view, setView] = useState<View>('list')
  const [openId, setOpenId] = useState<number | null>(null)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [shown, setShown] = useState<ShownAddress | null>(null)
  const botName = bots.find((choice) => choice.ref === bot)?.name ?? 'This bot'
  const listed = ordered(routines.items)
  const open = listed.find((routine) => routine.id === openId) ?? null
  const empty = !routines.loading && !routines.listError && listed.length === 0
  const add = () => setEditing({ routine: null })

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
            <LimitWarnings routines={listed} onEdit={(routine) => setEditing({ routine })} />
            <Body
              bot={bot}
              botName={botName}
              view={view}
              routines={routines}
              listed={listed}
              openId={openId}
              empty={empty}
              onOpen={(routine) => setOpenId(routine.id)}
              onAdd={add}
            />
            <p className="text-sm text-muted-foreground">
              {`Or ask ${botName} in a chat: "every weekday at 9:20, check my positions".`}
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
              onEdit={() => setEditing({ routine: open })}
              onOpenChat={onOpenChat}
            />
          </PanelFrame>
        ) : null}
      </div>
      {editing ? (
        <AutomationEditor
          routine={editing.routine}
          botName={botName}
          saving={routines.saving}
          onSave={(values, onError) =>
            routines.save(editing.routine, values, { onSaved: saved, onError })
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
  bot: RoutineBotRef
  bots: readonly BotChoice[]
  view: View
  adding: boolean
  onChangeBot: (bot: RoutineBotRef) => void
  onView: (view: View) => void
  onAdd: () => void
}

function Toolbar({ bot, bots, view, adding, onChangeBot, onView, onAdd }: ToolbarProps) {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2 md:px-6">
      <Select
        value={String(bot)}
        onValueChange={(value) => {
          const chosen = bots.find((choice) => String(choice.ref) === value)
          if (chosen) onChangeBot(chosen.ref)
        }}
      >
        <SelectTrigger size="sm" aria-label="Bot" className="w-48">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {bots.map((choice) => (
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
      {adding ? (
        <Button type="button" size="sm" className="ml-auto" onClick={onAdd}>
          <Plus aria-hidden />
          New automation
        </Button>
      ) : null}
    </div>
  )
}

interface BodyProps {
  bot: RoutineBotRef
  botName: string
  view: View
  routines: Routines
  listed: Routine[]
  openId: number | null
  empty: boolean
  onOpen: (routine: Routine) => void
  onAdd: () => void
}

function Body({ bot, botName, view, routines, listed, openId, empty, onOpen, onAdd }: BodyProps) {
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
    return (
      <EmptyState
        icon={CalendarClock}
        title="No automations yet"
        description={`Tasks ${botName} does on a schedule, when a webhook is called or when something happens to your orders. Each run opens a new chat.`}
        action={
          <Button type="button" className="mt-4" onClick={onAdd}>
            <Plus aria-hidden />
            New automation
          </Button>
        }
      />
    )
  }
  if (view === 'calendar')
    return <AutomationsCalendar bot={bot} routines={listed} onOpen={onOpen} />
  return (
    <AutomationList
      routines={listed}
      openId={openId}
      refusals={routines.refusals}
      switchOf={routines.switchOf}
      switching={routines.switching}
      onOpen={onOpen}
      onToggle={routines.setEnabled}
    />
  )
}

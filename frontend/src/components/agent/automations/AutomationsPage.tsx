import { CalendarClock, Plus } from 'lucide-react'
import { useState, useSyncExternalStore } from 'react'
import type { Routine, RoutineBotRef, RoutineValues } from '@/api/agent'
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

/** A bot's automations: its schedules, webhooks and events as a list or a week, each opening its card. */
export function AutomationsPage({ bot, bots, onChangeBot, onOpenChat }: AutomationsPageProps) {
  const routines = useRoutines(bot)
  const wide = useWide()
  const [view, setView] = useState<View>('list')
  const [openId, setOpenId] = useState<number | null>(null)
  const [editing, setEditing] = useState<Routine | 'new' | null>(null)
  const [shown, setShown] = useState<ShownAddress | null>(null)
  const botName = bots.find((choice) => choice.ref === bot)?.name ?? 'This bot'
  const listed = ordered(routines.items)
  const open = listed.find((routine) => routine.id === openId) ?? null
  const empty = !routines.loading && !routines.listError && listed.length === 0

  const saved = (routine: Routine) => {
    setEditing(null)
    setOpenId(routine.id)
    if (routine.address) setShown({ id: routine.id, address: routine.address })
  }
  const save =
    (routine: Routine | null) => (values: RoutineValues, onError: (message: string) => void) =>
      routines.save(routine, values, { onSaved: saved, onError })

  const panel = open ? (
    <AutomationPanel
      routine={open}
      address={shown?.id === open.id ? shown.address : null}
      onAddressDone={() => setShown(null)}
      onClose={wide ? () => setOpenId(null) : undefined}
      starting={routines.running === open.id}
      undoing={routines.undoing === open.id}
      replacing={routines.replacing === open.id}
      refusal={routines.refusals[open.id] ?? null}
      onRun={() => routines.runNow(open, () => undefined)}
      onToggle={(enabled) => routines.setEnabled(open, enabled)}
      onEdit={() => setEditing(open)}
      onUndo={() => routines.undo(open)}
      onDelete={() => routines.remove(open, () => setOpenId(null))}
      onReplaceAddress={() =>
        routines.replaceAddress(open, (address) => setShown({ id: open.id, address }))
      }
      onOpenChat={onOpenChat}
    />
  ) : null

  return (
    <div className="flex min-h-0 flex-1 flex-col">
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
          onValueChange={(value) => setView(value === 'calendar' ? 'calendar' : 'list')}
        >
          <TabsList aria-label="Show as">
            <TabsTrigger value="list">List</TabsTrigger>
            <TabsTrigger value="calendar">Calendar</TabsTrigger>
          </TabsList>
        </Tabs>
        {empty ? null : (
          <Button type="button" size="sm" className="ml-auto" onClick={() => setEditing('new')}>
            <Plus aria-hidden />
            New automation
          </Button>
        )}
      </div>
      <div className="flex min-h-0 flex-1">
        <div className="min-h-0 min-w-0 flex-1 overflow-y-auto">
          <div
            className={
              view === 'list'
                ? 'mx-auto w-full max-w-3xl space-y-4 p-4 md:p-6'
                : 'mx-auto w-full max-w-6xl space-y-4 p-4 md:p-6'
            }
          >
            <LimitWarnings
              routines={listed}
              refusals={routines.refusals}
              saving={routines.limiting}
              onRaise={routines.setLimit}
            />
            {routines.listError ? (
              <Alert variant="destructive">
                <AlertDescription className="flex flex-wrap items-center gap-4">
                  <span className="min-w-0 flex-1">{`${routines.listError}. Check that OpenAlgo is running, then try again.`}</span>
                  <Button type="button" size="sm" variant="outline" onClick={routines.retry}>
                    Retry
                  </Button>
                </AlertDescription>
              </Alert>
            ) : routines.loading ? (
              <output className="block space-y-2">
                <span className="sr-only">Loading automations</span>
                {Array.from({ length: LOADING_ROWS }, (_, index) => (
                  <Skeleton key={`row-${index}`} className="h-16 w-full" />
                ))}
              </output>
            ) : empty ? (
              <EmptyState
                icon={CalendarClock}
                title="No automations yet"
                description={`Tasks ${botName} does on a schedule, when a webhook is called or when something happens to your orders. Each run opens a new chat.`}
                action={
                  <Button type="button" className="mt-4" onClick={() => setEditing('new')}>
                    <Plus aria-hidden />
                    New automation
                  </Button>
                }
              />
            ) : view === 'calendar' ? (
              <AutomationsCalendar
                bot={bot}
                routines={listed}
                onOpen={(routine) => setOpenId(routine.id)}
              />
            ) : (
              <AutomationList
                routines={listed}
                openId={openId}
                refusals={routines.refusals}
                switchOf={routines.switchOf}
                onOpen={(routine) => setOpenId(routine.id)}
                onToggle={routines.setEnabled}
              />
            )}
            <p className="text-sm text-muted-foreground">
              {`Or ask ${botName} in a chat: "every weekday at 9:20, check my positions".`}
            </p>
          </div>
        </div>
        {wide && panel ? (
          <aside aria-label="Automation" className="w-96 shrink-0 border-l bg-background">
            {panel}
          </aside>
        ) : null}
      </div>
      <Sheet
        open={!wide && panel !== null}
        onOpenChange={(next) => (next ? null : setOpenId(null))}
      >
        <SheetContent className="w-full gap-0 p-0 sm:max-w-md">
          <SheetHeader className="sr-only">
            <SheetTitle>{open?.name ?? 'Automation'}</SheetTitle>
            <SheetDescription>{open?.described ?? ''}</SheetDescription>
          </SheetHeader>
          {panel}
        </SheetContent>
      </Sheet>
      {editing ? (
        <AutomationEditor
          routine={editing === 'new' ? null : editing}
          botName={botName}
          saving={routines.saving}
          onSave={save(editing === 'new' ? null : editing)}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </div>
  )
}

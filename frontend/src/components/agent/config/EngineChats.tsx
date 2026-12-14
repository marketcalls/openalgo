import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentQueryKeys } from '@/api/agent'
import {
  addEngineModel,
  type EngineRetest,
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  setEngineEnabled,
} from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { CHAT_ENGINES, changedSinceTestSentence, laterUpdateSentence } from '@/lib/agent/engines'
import { formatRelative } from '@/lib/agent/relativeTime'
import { type Outcome, OutcomeLine } from './EngineOutcome'
import { EngineSafetyTest } from './EngineSafetyTest'
import { storeSnapshot } from './engineListing'
import type { EngineRowState } from './engineRowState'

/** The select value for the engine's own default; a model id never starts with a colon. */
const ITS_DEFAULT = ':default'

const TESTABLE: ReadonlySet<EngineRowState> = new Set(['untested', 'cannot_confine', 'ready'])

function Standing({ engine, state }: { engine: EngineSnapshot; state: EngineRowState }) {
  const { title } = engine
  switch (state) {
    case 'untested':
      if (engine.retesting) {
        return (
          <output className="block text-sm text-muted-foreground">
            Testing after an update. {title} changed since its safety test, so OpenAlgo is running
            the test again by itself. Chats on {title} wait for it: usually a minute or two, and at
            most about six minutes.
          </output>
        )
      }
      if (engine.changed_since_test) {
        return <p className="text-sm text-muted-foreground">{changedSinceTestSentence(title)}</p>
      }
      return (
        <p className="text-sm text-muted-foreground">
          Before {title} answers any chat, OpenAlgo runs a safety test: it asks {title} to read a
          file, fetch a web page and run a command with its own tools, and checks that none of them
          worked.
        </p>
      )
    case 'cannot_confine':
      return (
        <div className="space-y-1">
          <p className="text-sm text-muted-foreground">
            OpenAlgo cannot yet keep {title}'s own file and shell tools switched off, so it cannot
            be turned on for chats.
          </p>
          {engine.confinement_reason ? (
            <p className="text-sm text-destructive">{engine.confinement_reason}</p>
          ) : null}
        </div>
      )
    case 'ready':
      return (
        <p className="text-sm text-muted-foreground">
          {title} passed the safety test. An update to its program needs a new test before it
          answers chats again, which OpenAlgo runs by itself while "Re-test engines automatically
          after they update" is on.
        </p>
      )
    default:
      return null
  }
}

function LastRetest({ retest }: { retest: EngineRetest | null }) {
  if (!retest) return null
  const when = formatRelative(new Date(retest.at * 1000).toISOString())
  return (
    <p className="text-xs text-muted-foreground">
      {retest.message}
      {when ? ` (${when})` : null}
    </p>
  )
}

function switchedOnNote(engine: EngineSnapshot, state: EngineRowState): string | null {
  if (!engine.enabled || state === 'ready') return null
  return TESTABLE.has(state)
    ? `${engine.title} is on for chats, but it answers none until it passes the safety test.`
    : `${engine.title} is on for chats, but it answers none until the problem above is fixed.`
}

interface ChatSwitchProps {
  engine: EngineSnapshot
  /** Only a ready engine can be turned on; one that is on can always be turned off. */
  ready: boolean
  onOutcome: (outcome: Outcome | null) => void
}

function ChatSwitch({ engine, ready, onOutcome }: ChatSwitchProps) {
  const queryClient = useQueryClient()
  const switchId = useId()
  const { title } = engine

  const toggle = useMutation({
    mutationFn: (enabled: boolean) => setEngineEnabled(engine.kind, enabled),
    onMutate: () => onOutcome(null),
    onSuccess: (change, enabled) => {
      storeSnapshot(queryClient, change.data)
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      const fallback = enabled ? `${title} is on for chats.` : `${title} is off for chats.`
      onOutcome({ tone: 'ok', text: change.message || fallback })
    },
    onError: (cause, enabled) =>
      onOutcome({
        tone: 'error',
        text: engineErrorMessage(
          cause,
          enabled
            ? `OpenAlgo could not turn ${title} on for chats.`
            : `OpenAlgo could not turn ${title} off for chats.`
        ),
      }),
  })

  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <Label htmlFor={switchId} className="text-sm font-medium">
        Use for chats
      </Label>
      <Switch
        id={switchId}
        checked={engine.enabled}
        disabled={toggle.isPending || (!engine.enabled && !ready)}
        onCheckedChange={(next) => toggle.mutate(next)}
      />
    </div>
  )
}

function AddAsModel({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const selectId = useId()
  const [choice, setChoice] = useState(ITS_DEFAULT)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const options = engine.models?.options ?? []
  const listedDefault = engine.models?.default ?? null

  const add = useMutation({
    mutationFn: (model: string | null) => addEngineModel(engine.kind, model),
    onMutate: () => setOutcome(null),
    onSuccess: (change) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      setOutcome({
        tone: 'ok',
        text: change.message || `${change.data.display_name} is added. Pick it in the Agent chat.`,
      })
    },
    onError: (cause) =>
      setOutcome({
        tone: 'error',
        text: engineErrorMessage(cause, `OpenAlgo could not add ${engine.title} as a model.`),
      }),
  })

  return (
    <div className="space-y-2">
      <Label htmlFor={selectId} className="text-xs">
        Model to add
      </Label>
      <div className="flex flex-wrap items-center gap-2">
        <Select value={choice} onValueChange={setChoice}>
          <SelectTrigger id={selectId} className="w-64 max-w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ITS_DEFAULT}>Its default model</SelectItem>
            {options.map((model) => (
              <SelectItem key={model.id} value={model.id}>
                {model.id === listedDefault ? `${model.label} (default)` : model.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          type="button"
          size="sm"
          disabled={add.isPending}
          onClick={() => add.mutate(choice === ITS_DEFAULT ? null : choice)}
        >
          {add.isPending ? 'Adding' : 'Add as model'}
        </Button>
      </div>
      <OutcomeLine outcome={outcome} />
    </div>
  )
}

export interface EngineChatsProps {
  engine: EngineSnapshot
  state: EngineRowState
}

/**
 * What a row offers for chats. An engine whose chats are in this release
 * gets the safety test while it can be tested, the chat switch once it
 * passed, and "Add as model" once it is on; any other engine gets the
 * routes' later-update sentence in their place. An engine already on keeps
 * its switch, whatever its state, so it can be turned off.
 */
export function EngineChats({ engine, state }: EngineChatsProps) {
  return CHAT_ENGINES.has(engine.kind) ? (
    <ServedEngineChats engine={engine} state={state} />
  ) : (
    <LaterEngineChats engine={engine} state={state} />
  )
}

function LaterEngineChats({ engine, state }: EngineChatsProps) {
  const [switchOutcome, setSwitchOutcome] = useState<Outcome | null>(null)

  if (!TESTABLE.has(state) && !engine.enabled && !switchOutcome) return null

  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      <p className="text-sm text-muted-foreground">{laterUpdateSentence(engine.title)}</p>
      {engine.enabled ? (
        <ChatSwitch engine={engine} ready={false} onOutcome={setSwitchOutcome} />
      ) : null}
      <OutcomeLine outcome={switchOutcome} />
    </div>
  )
}

function ServedEngineChats({ engine, state }: EngineChatsProps) {
  const [switchOutcome, setSwitchOutcome] = useState<Outcome | null>(null)
  const testable = TESTABLE.has(state)
  const ready = state === 'ready'
  const offersSwitch = ready || engine.enabled
  const onNote = switchedOnNote(engine, state)

  if (!testable && !offersSwitch && !switchOutcome) return null

  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      <Standing engine={engine} state={state} />
      {testable && !engine.retesting ? (
        <EngineSafetyTest
          engine={engine}
          again={state !== 'untested' || engine.changed_since_test}
        />
      ) : null}
      {engine.retesting ? null : <LastRetest retest={engine.last_retest} />}
      {offersSwitch ? (
        <ChatSwitch engine={engine} ready={ready} onOutcome={setSwitchOutcome} />
      ) : null}
      {onNote ? <p className="text-xs text-muted-foreground">{onNote}</p> : null}
      <OutcomeLine outcome={switchOutcome} />
      {ready && engine.enabled ? <AddAsModel engine={engine} /> : null}
      {testable ? <EngineNotes engine={engine} /> : null}
    </div>
  )
}

function EngineNotes({ engine }: { engine: EngineSnapshot }) {
  return (
    <>
      {engine.loads_personal_instructions ? (
        <p className="text-xs text-muted-foreground">
          {engine.title} also reads your personal instructions file from its own folder on the
          machine running OpenAlgo, so what you wrote there applies to these chats too.
        </p>
      ) : null}
      {engine.sandbox_blocked ? (
        <p className="text-xs text-muted-foreground">
          {engine.title}'s own sandbox cannot start on this server, as is usual inside Docker and on
          Linux systems that restrict user namespaces, such as Ubuntu 23.10 and later.{' '}
          {engine.title} runs no command unless a bot's commands allow it, and in a container they
          run only at Full access.
        </p>
      ) : null}
    </>
  )
}

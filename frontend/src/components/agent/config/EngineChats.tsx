import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentQueryKeys } from '@/api/agent'
import {
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  setEngineEnabled,
} from '@/api/agentEngines'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { CHAT_ENGINES, changedSinceTestSentence } from '@/lib/agent/engines'
import { type Outcome, OutcomeLine } from './EngineOutcome'
import { EngineSafetyTest } from './EngineSafetyTest'
import { storeSnapshot } from './engineListing'
import type { EngineRowState } from './engineRowState'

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
      if (engine.testing || engine.test_waiting) {
        return (
          <output className="block text-sm text-muted-foreground">
            Checking safety.{' '}
            {engine.testing
              ? `OpenAlgo is testing that ${title}'s own tools stay switched off.`
              : `The test of ${title} starts by itself as soon as OpenAlgo is free to run it.`}{' '}
            This usually takes a minute or two.
            {engine.enabled ? '' : ` Turn ${title} on here once it passes.`}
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
            <p className="text-sm text-loss">{engine.confinement_reason}</p>
          ) : null}
        </div>
      )
    case 'ready':
      return (
        <p className="text-sm text-muted-foreground">
          {title} passed the safety test. An update to its program needs a new test before it
          answers chats again, which OpenAlgo runs by itself while "Test engines automatically" is
          on.
        </p>
      )
    default:
      return null
  }
}

function switchedOnNote(engine: EngineSnapshot, state: EngineRowState): string | null {
  if (!engine.enabled || state === 'ready') return null
  return TESTABLE.has(state)
    ? `${engine.title} is on for chats, but it answers none until it passes the safety test.`
    : `${engine.title} is on for chats, but it answers none until the problem above is fixed.`
}

interface ChatSwitchProps {
  engine: EngineSnapshot
  /** It can be turned on; one that is on can always be turned off. */
  canTurnOn: boolean
  onOutcome: (outcome: Outcome | null) => void
}

function ChatSwitch({ engine, canTurnOn, onOutcome }: ChatSwitchProps) {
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
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
      if (change.data.enabled !== enabled) return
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
        disabled={toggle.isPending || (!engine.enabled && !canTurnOn)}
        onCheckedChange={(next) => toggle.mutate(next)}
      />
    </div>
  )
}

export interface EngineChatsProps {
  engine: EngineSnapshot
  state: EngineRowState
}

/**
 * What a row offers for chats: the safety test on every engine this server can
 * run, with why it cannot run yet when it cannot; the chat switch once the engine passed, or when
 * turning it on starts its first test; and once it is on, where its models are:
 * the chat's model menu lists them. An engine already on keeps its switch,
 * whatever its state, so it can be turned off.
 */
export function EngineChats({ engine, state }: EngineChatsProps) {
  const [switchOutcome, setSwitchOutcome] = useState<Outcome | null>(null)
  const served = CHAT_ENGINES.has(engine.kind)
  const testable = served && TESTABLE.has(state)
  const ready = served && state === 'ready'
  const startsTest = engine.turning_on_tests && !engine.testing && !engine.test_waiting
  const onNote = served ? switchedOnNote(engine, state) : null
  const neverRunsHere = state === 'unavailable'
  if (neverRunsHere && !engine.enabled) return null

  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      {testable ? <Standing engine={engine} state={state} /> : null}
      {neverRunsHere ? null : <EngineSafetyTest engine={engine} />}
      <CommandSandboxLine engine={engine} />
      {ready || engine.enabled || startsTest ? (
        <ChatSwitch engine={engine} canTurnOn={ready || startsTest} onOutcome={setSwitchOutcome} />
      ) : null}
      {startsTest && !engine.enabled ? (
        <p className="text-xs text-muted-foreground">Turning it on runs the safety test first.</p>
      ) : null}
      {onNote ? <p className="text-xs text-muted-foreground">{onNote}</p> : null}
      <OutcomeLine outcome={switchOutcome} />
      {ready && engine.enabled ? (
        <p className="text-xs text-muted-foreground">
          {engine.title}'s models are in a chat's model menu: choose AI, then {engine.title}.
        </p>
      ) : null}
      {testable ? <EngineNotes engine={engine} /> : null}
    </div>
  )
}

function CommandSandboxLine({ engine }: { engine: EngineSnapshot }) {
  const found = engine.command_sandbox
  if (!found) return null
  return <OutcomeLine outcome={{ tone: found.held ? 'ok' : 'error', text: found.message }} />
}

function namesWithOr(names: string[]): string {
  if (names.length < 2) return names.join('')
  return `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}`
}

function EngineNotes({ engine }: { engine: EngineSnapshot }) {
  return (
    <>
      {engine.tripped_by.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          If {engine.title}'s model calls {namesWithOr(engine.tripped_by)}, OpenAlgo switches it off
          until you run the Test again.
        </p>
      ) : null}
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

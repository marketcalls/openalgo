import type { EngineSnapshot } from '@/api/agentEngines'
import { CHAT_ENGINES, changedSinceTestSentence } from '@/lib/agent/engines'
import { OutcomeLine } from './EngineOutcome'
import { EngineSafetyTest } from './EngineSafetyTest'
import { changedSinceTest, type EngineRowState } from './engineRowState'

const TESTABLE: ReadonlySet<EngineRowState> = new Set(['untested', 'cannot_confine', 'ready'])

function SwitchedOff({ title }: { title: string }) {
  return (
    <p className="text-sm text-muted-foreground">
      {title} is off, and OpenAlgo does not test it by itself. Press Test to use it again: once it
      passes, every chat, bot and routine set to {title} runs on it.
    </p>
  )
}

/** Why an engine is kept off chats, unless its last test's own message, shown below, says it. */
function reasonToShow(engine: EngineSnapshot): string | null {
  const reason = engine.confinement_reason
  const said = !engine.testing && reason !== null && engine.last_test?.message.includes(reason)
  return said ? null : reason
}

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
          </output>
        )
      }
      if (engine.switched_off) return <SwitchedOff title={title} />
      if (changedSinceTest(engine)) {
        return <p className="text-sm text-muted-foreground">{changedSinceTestSentence(title)}</p>
      }
      return (
        <p className="text-sm text-muted-foreground">
          Before {title} answers any chat, OpenAlgo runs a safety test: it asks {title} to read a
          file, fetch a web page and run a command with its own tools, and checks that none of them
          worked.
        </p>
      )
    case 'cannot_confine': {
      const reason = reasonToShow(engine)
      return (
        <div className="space-y-1">
          <p className="text-sm text-muted-foreground">
            OpenAlgo cannot yet keep {title}'s own file and shell tools switched off, so it answers
            no chat.
          </p>
          {reason ? <p className="text-sm text-loss">{reason}</p> : null}
        </div>
      )
    }
    case 'ready':
      if (engine.switched_off) return <SwitchedOff title={title} />
      if (engine.changed_since_test) {
        return <p className="text-sm text-muted-foreground">{changedSinceTestSentence(title)}</p>
      }
      return (
        <p className="text-sm text-muted-foreground">
          {title} is ready. Choose it in any chat. An update to its program needs a new test before
          it answers chats again, which OpenAlgo runs by itself while "Test engines automatically"
          is on.
        </p>
      )
    default:
      return null
  }
}

export interface EngineChatsProps {
  engine: EngineSnapshot
  state: EngineRowState
}

/**
 * Whether an engine answers chats, and the safety test that decides it, on every
 * engine this server can run. Passing is all it takes: there is nothing to turn on.
 */
export function EngineChats({ engine, state }: EngineChatsProps) {
  if (state === 'unavailable') return null
  const testable = CHAT_ENGINES.has(engine.kind) && TESTABLE.has(state)
  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      {testable ? <Standing engine={engine} state={state} /> : null}
      <EngineSafetyTest engine={engine} />
      <CommandSandboxLine engine={engine} />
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

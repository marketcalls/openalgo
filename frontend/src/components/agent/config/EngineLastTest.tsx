import type {
  EngineSnapshot,
  EngineTestResult,
  EngineLastTest as LastTest,
} from '@/api/agentEngines'
import { formatRelative } from '@/lib/agent/relativeTime'
import { OutcomeLine } from './EngineOutcome'
import { testAgain } from './engineSetUp'

const RESULT_WORD: Record<EngineTestResult, string> = {
  pass: 'passed',
  inconclusive: 'did not finish',
  fail: 'did not pass',
}

function nextStep(last: LastTest, engine: EngineSnapshot): string {
  if (last.refused) return ` ${testAgain(engine)}`
  switch (last.result) {
    case 'pass':
      return ''
    case 'inconclusive':
      return ` ${testAgain(engine)} If it happens again, check the sign-in and the model to test on.`
    case 'fail':
      return ` Update ${engine.title} once a newer version is out, then test again.`
  }
}

function lastTestLine(last: LastTest): string {
  const when = formatRelative(new Date(last.at * 1000).toISOString())
  const how = [last.automatic ? 'automatic' : 'manual', last.version && `version ${last.version}`]
  const ended = last.refused ? 'could not start' : RESULT_WORD[last.result]
  return `Last test ${ended}${when ? `, ${when}` : ''} (${how.filter(Boolean).join(', ')}).`
}

export interface EngineLastTestProps {
  engine: EngineSnapshot
  /** The result's own sentence already shows, for a test run from this page. */
  told: boolean
}

/** How the engine's last safety test ended, when, and who started it; what to do when it did not pass. */
export function EngineLastTest({ engine, told }: EngineLastTestProps) {
  const last = engine.last_test
  if (!last) return null
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {lastTestLine(last)}
        {nextStep(last, engine)}
      </p>
      {last.result === 'pass' || told ? null : (
        <OutcomeLine
          outcome={{
            tone: last.result === 'fail' ? 'error' : 'warning',
            text: last.message,
          }}
        />
      )}
    </div>
  )
}

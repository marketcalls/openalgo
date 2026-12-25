import type { EngineSnapshot } from '@/api/agentEngines'
import { cn } from '@/lib/utils'
import { type SetUpLine, setUpLines } from './engineSetUp'

const DOT: Record<SetUpLine['state'], string> = {
  done: 'bg-profit',
  now: 'bg-warning',
  stopped: 'bg-loss',
  next: 'bg-line',
}

const SAID: Record<SetUpLine['state'], string> = {
  done: 'done',
  now: 'now',
  stopped: 'stopped',
  next: 'to come',
}

/** Install, sign in and safety test, with what happened at each and what comes next. */
export function EngineSetUpSteps({ engine }: { engine: EngineSnapshot }) {
  const lines = setUpLines(engine)
  if (!lines) return null
  return (
    <ol aria-label={`Setting up ${engine.title}`} className="space-y-1">
      {lines.map(({ step, state, text }) => (
        <li
          key={step}
          aria-current={state === 'now' ? 'step' : undefined}
          className="flex items-baseline gap-2 text-xs leading-[18px]"
        >
          <span
            aria-hidden="true"
            className={cn('size-1.5 shrink-0 -translate-y-px rounded-full', DOT[state])}
          />
          <span className="w-20 shrink-0">
            {step}
            <span className="sr-only">, {SAID[state]}:</span>
          </span>
          <span className="min-w-0 break-words text-text-2">{text}</span>
        </li>
      ))}
    </ol>
  )
}

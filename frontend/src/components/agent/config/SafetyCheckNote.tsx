import type { EngineSnapshot } from '@/api/agentEngines'

/** What signing an engine in from OpenAlgo starts and spends, shown before the trader does it. */
export function SafetyCheckNote({ engine }: { engine: EngineSnapshot }) {
  if (!engine.tests_after_sign_in) return null
  return (
    <p className="text-xs text-muted-foreground">
      A quick safety check follows by itself and uses one short request on this{' '}
      {engine.sign_in_per_provider ? 'account or API key' : 'account'}.
    </p>
  )
}

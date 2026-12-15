import type { EngineSnapshot } from '@/api/agentEngines'

export type EngineRowState =
  | 'loading'
  | 'unavailable'
  | 'not_installed'
  | 'error'
  | 'signed_out'
  | 'untested'
  | 'cannot_confine'
  | 'ready'

export function engineRowState(engine: EngineSnapshot): EngineRowState {
  if (!engine.available) return 'unavailable'
  if (engine.checked_at === null) return 'loading'
  if (!engine.installed) return 'not_installed'
  if (engine.version === null || engine.needs_update || engine.too_new) return 'error'
  if (engine.signed_in === false) return 'signed_out'
  if (engine.confinement === 'cannot_confine') return 'cannot_confine'
  if (engine.confinement === 'confined') return 'ready'
  return 'untested'
}

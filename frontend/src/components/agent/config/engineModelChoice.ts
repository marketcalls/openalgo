import type { EngineSnapshot } from '@/api/agentEngines'

/** The select value for the engine's own default; a model id never starts with a colon. */
export const ITS_DEFAULT = ':default'

/** The model a select value names: null for the engine's own default. */
export function chosenModel(value: string): string | null {
  return value === ITS_DEFAULT ? null : value
}

/** The select value for `model`, or the engine's own default when the engine does not list it. */
export function modelValue(engine: EngineSnapshot, model: string | null): string {
  const listed = engine.models?.options ?? []
  return model !== null && listed.some((option) => option.id === model) ? model : ITS_DEFAULT
}

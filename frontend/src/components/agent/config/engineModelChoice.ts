import type { EngineModel, EngineSignInFailure, EngineSnapshot } from '@/api/agentEngines'

/** The select value for the engine's own default; a model id never starts with a colon. */
export const ITS_DEFAULT = ':default'

/** The model a select value names: null for the engine's own default. */
export function chosenModel(value: string): string | null {
  return value === ITS_DEFAULT ? null : value
}

/** The select value for `model`: null is the engine's own default. */
export function modelValue(model: string | null): string {
  return model ?? ITS_DEFAULT
}

function provider(id: string): string | null {
  const slash = id.indexOf('/')
  return slash > 0 ? id.slice(0, slash) : null
}

/** The sign-in `id` answers through: its listed group, else that of another
 * listed model of the same provider. */
export function groupOf(engine: EngineSnapshot, id: string): string | null {
  const options = engine.models?.options ?? []
  const listed = options.find((model) => model.id === id)
  if (listed) return listed.group ?? null
  const own = provider(id)
  if (!own) return null
  return options.find((model) => provider(model.id) === own && model.group)?.group ?? null
}

/** `id` as the trader knows it: "OpenCode Zen: gpt-6.2-astra". */
export function modelName(engine: EngineSnapshot, id: string): string {
  const group = groupOf(engine, id)
  if (!group) return engine.models?.options.find((model) => model.id === id)?.label ?? id
  return `${group}: ${id.slice(id.indexOf('/') + 1)}`
}

export interface ModelGroup {
  name: string | null
  models: EngineModel[]
}

/** The listed models by sign-in, in the order the listing first names each. */
export function modelGroups(options: EngineModel[]): ModelGroup[] {
  const groups = new Map<string | null, EngineModel[]>()
  for (const model of options) {
    const name = model.group ?? null
    groups.set(name, [...(groups.get(name) ?? []), model])
  }
  return [...groups].map(([name, models]) => ({ name, models }))
}

/** The last failure real chats met on the sign-in named `group`. */
export function signInFailure(
  engine: EngineSnapshot,
  group: string | null
): EngineSignInFailure | null {
  if (!group) return null
  return engine.sign_ins.find((signIn) => signIn.name === group)?.failure ?? null
}

/** The sign-in the model a select value names answers through, with its last failure. */
export function chosenSignIn(
  engine: EngineSnapshot,
  value: string
): { name: string; failure: EngineSignInFailure } | null {
  const name = value === ITS_DEFAULT ? null : groupOf(engine, value)
  const failure = signInFailure(engine, name)
  return name && failure ? { name, failure } : null
}

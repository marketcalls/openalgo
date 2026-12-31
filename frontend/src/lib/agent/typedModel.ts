// Partly ported from OpenMausBot (shared/opencode-model-id.ts, src/lib/model-choices.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: adapted to OpenAlgo's model catalog and menu.
import type { CatalogTyped } from '@/api/agent'
import type { MenuAi, MenuModel } from './modelMenu'

const PROVIDER_MODEL = /^[A-Za-z0-9][\w.-]{0,63}\/[A-Za-z0-9][\w.:@+/-]{0,199}$/
const TURN_MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/+[\]-]{0,127}$/

/** The `provider/model` id in `query`, when an engine can be given it as a model typed by hand; else null. */
export function typedModelId(query: string): string | null {
  const id = query.trim()
  if (!PROVIDER_MODEL.test(id) || id.endsWith('/')) return null
  return TURN_MODEL.test(`typed::${id}`) ? id : null
}

/** The name a model typed by hand is picked by, when it runs under a provider the engine lists; else null. */
export function typedModelName(typed: CatalogTyped, query: string): string | null {
  const id = typedModelId(query)
  if (id === null) return null
  const provider = id.slice(0, id.indexOf('/'))
  return typed.providers.includes(provider) ? `${typed.name_prefix}${id}` : null
}

export function typedModelLabel(id: string): string {
  return `${id} (typed by hand)`
}

/** The model typed in the search box, offered by hand when the AI runs it and lists no model of that name. */
export function typedMenuModel(ai: MenuAi, query: string): MenuModel | null {
  if (!ai.typed) return null
  const name = typedModelName(ai.typed, query)
  if (name === null) return null
  const id = name.slice(ai.typed.name_prefix.length)
  const plain = `${ai.typed.name_prefix.slice(0, ai.typed.name_prefix.indexOf('/') + 1)}${id}`
  if (ai.models.some((model) => model.name === name || model.name === plain)) return null
  const like = ai.models[0]
  return {
    key: `${ai.key}\n${name}`,
    aiKey: ai.key,
    name,
    label: typedModelLabel(id),
    reasoning: like?.reasoning ?? false,
    row: null,
    refusal: ai.refusal,
    signIn: null,
  }
}

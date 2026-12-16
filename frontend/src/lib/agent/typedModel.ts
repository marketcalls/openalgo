import type { CatalogTyped } from '@/api/agent'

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

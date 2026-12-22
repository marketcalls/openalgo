import type { Library } from '@openuidev/react-lang'

/**
 * One positional parameter of a component, as `render_ui` checks a call.
 *
 * `enum` lists the words the parameter takes when it takes nothing else.
 */
export interface ComponentParameter {
  name: string
  required: boolean
  enum?: string[]
}

type SchemaDefs = Record<string, Record<string, unknown>>

function wordsOf(schema: unknown, defs: SchemaDefs): string[] | undefined {
  if (!schema || typeof schema !== 'object') return undefined
  const node = schema as Record<string, unknown>
  const ref = typeof node.$ref === 'string' ? defs[node.$ref.split('/').pop() ?? ''] : undefined
  const target = ref ?? node
  const words = target.enum
  if (target.type !== 'string' || !Array.isArray(words)) return undefined
  return words.filter((word): word is string => typeof word === 'string')
}

/**
 * Each component's parameters in the order a call passes them, read from the
 * library's JSON Schema, whose property order is the positional order.
 *
 * @param library - The library the browser renders with.
 */
export function componentParameters(library: Library): Record<string, ComponentParameter[]> {
  const defs = (library.toJSONSchema().$defs ?? {}) as SchemaDefs
  const out: Record<string, ComponentParameter[]> = {}
  for (const name of Object.keys(library.components).sort()) {
    const def = defs[name] ?? {}
    const properties = (def.properties ?? {}) as Record<string, unknown>
    const required = new Set(Array.isArray(def.required) ? def.required : [])
    out[name] = Object.entries(properties).map(([key, schema]) => {
      const words = wordsOf(schema, defs)
      return { name: key, required: required.has(key), ...(words ? { enum: words } : {}) }
    })
  }
  return out
}

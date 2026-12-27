import type { Library } from '@openuidev/react-lang'

/**
 * What a parameter does with a number or a text written into it.
 *
 * - `figure`: draws it as a figure, however short.
 * - `place`: puts a mark there on a map.
 * - `text`: shows it as words of its own, where a lone number is a figure.
 * - `level`: the value a picker starts at, or the height of a drawn bar, a
 *   figure from three digits on.
 * - `options`: named settings, of which only texts are shown, such as a suffix.
 * - `size`: lays the part out, limits it or bounds a pick, and shows nothing.
 *
 * A parameter with none of these is a name or a choice.
 */
export type ParameterHolds = 'figure' | 'place' | 'text' | 'level' | 'options' | 'size'

/**
 * One positional parameter of a component, as `render_ui` checks a call.
 *
 * `enum` lists the words the parameter takes when it takes nothing else.
 */
export interface ComponentParameter {
  name: string
  required: boolean
  enum?: string[]
  holds?: ParameterHolds
}

type SchemaNode = Record<string, unknown>
type SchemaDefs = Record<string, SchemaNode>

/**
 * Parameters typed as one number that lays a part out, limits it or is a
 * coordinate of a drawn shape. A definition types these as it types a figure,
 * so any number parameter left out of this list holds a figure.
 */
const SIZES = new Set([
  'columns',
  'cx',
  'cy',
  'flex',
  'gap',
  'height',
  'itemWidth',
  'limit',
  'maxLines',
  'minChildWidth',
  'opacity',
  'padding',
  'pageSize',
  'r',
  'radius',
  'rows',
  'rx',
  'ry',
  'seconds',
  'size',
  'step',
  'strokeWidth',
  'width',
  'x',
  'x1',
  'x2',
  'y',
  'y1',
  'y2',
])
/** The shape and the frame of a drawing, written as code: `M3 3 L 9 9`. */
const DRAWING_CODE = new Set(['d', 'viewBox'])
/** Number parameters whose usual value, 0, is not a figure, but whose value moves what is shown. */
const ORIGINS = new Set(['midpoint'])
const PLACES = new Set(['lats', 'lons'])
/** Text parameters that show words of their own, not the name of a figure. */
const SHOWN_TEXT = new Set([
  'back',
  'content',
  'description',
  'front',
  'hint',
  'subtitle',
  'text',
  'title',
  'trigger',
])

function wordsOf(schema: unknown, defs: SchemaDefs): string[] | undefined {
  if (!schema || typeof schema !== 'object') return undefined
  const node = schema as SchemaNode
  const ref = typeof node.$ref === 'string' ? defs[node.$ref.split('/').pop() ?? ''] : undefined
  const target = ref ?? node
  const words = target.enum
  if (target.type !== 'string' || !Array.isArray(words)) return undefined
  return words.filter((word): word is string => typeof word === 'string')
}

/** What a schema takes, one entry for each member of a union, without the parts it may hold. */
function membersOf(schema: unknown, types: SchemaDefs): SchemaNode[] {
  if (!schema || typeof schema !== 'object') return []
  const node = schema as SchemaNode
  if (typeof node.$ref === 'string')
    return membersOf(types[node.$ref.split('/').pop() ?? ''], types)
  const union = node.anyOf ?? node.oneOf
  return Array.isArray(union) ? union.flatMap((member) => membersOf(member, types)) : [node]
}

function takes(member: SchemaNode, type: string): boolean {
  return Array.isArray(member.type) ? member.type.includes(type) : member.type === type
}

/** Whether a list or a record holds numbers, or anything at all. */
function listsNumbers(member: SchemaNode, types: SchemaDefs): boolean {
  return [member.items, member.additionalProperties]
    .flatMap((held) => membersOf(held, types))
    .some((held) => !('type' in held) || takes(held, 'number') || listsNumbers(held, types))
}

function namesFields(member: SchemaNode, types: SchemaDefs): boolean {
  return (
    'properties' in member || membersOf(member.items, types).some((item) => 'properties' in item)
  )
}

function holdsOf(
  name: string,
  schema: unknown,
  types: SchemaDefs,
  picked: ReadonlySet<string>,
  isRequired: boolean
): ParameterHolds | undefined {
  const members = membersOf(schema, types)
  const isNumber = members.some((member) => takes(member, 'number'))
  const isDrawnHeight = name === 'height' && isRequired
  if (DRAWING_CODE.has(name) || (isNumber && SIZES.has(name) && !isDrawnHeight)) return 'size'
  if (isNumber && (picked.has(name) || ORIGINS.has(name) || isDrawnHeight)) return 'level'
  if (picked.has(name)) return undefined
  const boundsPick = isNumber && picked.size > 0
  if (boundsPick) return 'size'
  if (isNumber || members.some((member) => listsNumbers(member, types))) {
    return PLACES.has(name) ? 'place' : 'figure'
  }
  if (members.some((member) => namesFields(member, types))) return 'options'
  if (SHOWN_TEXT.has(name) && members.some((member) => takes(member, 'string'))) return 'text'
  return undefined
}

/** The parameters a component binds to a `$variable`, which its signature marks. */
function pickedParameters(signature: string): Set<string> {
  return new Set([...signature.matchAll(/(\w+)\??: \$binding</g)].map(([, name]) => name))
}

/**
 * Each component's parameters in the order a call passes them, read from the
 * library's JSON Schema, whose property order is the positional order.
 *
 * @param library - The library the browser renders with.
 */
export function componentParameters(library: Library): Record<string, ComponentParameter[]> {
  const defs = (library.toJSONSchema().$defs ?? {}) as SchemaDefs
  const names = Object.keys(library.components).sort()
  const types = Object.fromEntries(
    Object.entries(defs).filter(
      ([name, def]) => !(name in library.components) && Object.keys(def).length > 0
    )
  )
  const signatures = library.toSpec().components
  const out: Record<string, ComponentParameter[]> = {}
  for (const name of names) {
    const def = defs[name] ?? {}
    const properties = (def.properties ?? {}) as Record<string, unknown>
    const required = new Set(Array.isArray(def.required) ? def.required : [])
    const picked = pickedParameters(signatures[name]?.signature ?? '')
    out[name] = Object.entries(properties).map(([key, schema]) => {
      const words = wordsOf(schema, defs)
      const holds = holdsOf(key, schema, types, picked, required.has(key))
      return {
        name: key,
        required: required.has(key),
        ...(words ? { enum: words } : {}),
        ...(holds ? { holds } : {}),
      }
    })
  }
  return out
}

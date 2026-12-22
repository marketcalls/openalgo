/**
 * Which figures of a view its author wrote, rather than read with a Query.
 *
 * Security invariant: a number nobody read must never look as if it was, so
 * only a Query's answer counts as read. A literal, a `$variable`'s value, one
 * branch of a choice, a fallback beside a read, an argument a function passes
 * on and a factor a read is worked on with are all written. A number that only
 * decides (a condition, a row index, the decimals of a format) shows nothing of
 * its own, and a power of ten or a half only moves the unit of a read or
 * averages two, so neither counts.
 *
 * `services/agent/written_figures.py` answers the same question on the server,
 * and `test/fixtures/agent_views/typed_figures.json` holds both to the same
 * cases.
 */

import { createParser, type ElementNode, type Library } from '@openuidev/react-lang'

type Schema = ReturnType<Library['toJSONSchema']>

/** An expression node of `@openuidev/lang-core` 1.3's syntax tree, as a parse result holds it. */
interface ExprNode {
  k: string
  [part: string]: unknown
}

const EXPR_KINDS = new Set([
  'Comp',
  'Ref',
  'StateRef',
  'RuntimeRef',
  'BinOp',
  'UnaryOp',
  'Ternary',
  'Member',
  'Index',
  'Assign',
  'Str',
  'Num',
  'Bool',
  'Null',
  'Arr',
  'Obj',
  'Ph',
])

/** Props that hold figures, where any number written in them is one. */
const FIGURE_PROPS = new Set([
  'data',
  'rows',
  'reference',
  'value',
  'values',
  'previous',
  'target',
  'pace',
  'baseline',
  'xs',
  'ys',
  'sizes',
  'before',
  'after',
  'estimates',
  'lows',
  'highs',
  'mins',
  'q1s',
  'medians',
  'q3s',
  'maxes',
  'lats',
  'lons',
])
/** Text props where a lone number is a figure, however short: `Title("45%")`. */
const SHOWN_TEXT = new Set([
  'text',
  'title',
  'description',
  'subtitle',
  'hint',
  'content',
  'front',
  'back',
  'trigger',
])
/** Components whose `value` is what the trader picks. */
const CONTROLS = new Set([
  'Checkbox',
  'ChipFilter',
  'CompareToggle',
  'DatePicker',
  'DateRangeFilter',
  'Input',
  'MultiSelectFilter',
  'PeriodPicker',
  'RadioGroup',
  'SegmentedControl',
  'Select',
  'SelectFilter',
  'Slider',
  'TextArea',
])
/** Cited pages: an address or a title is not a figure of the view. */
const NOT_DRAWN = new Set(['WebSources'])

const UNIT =
  'k|m|l|b|t|bn|mn|tn|cr|crores?|lakhs?|lacs?|thousand|million|billion|trillion|bps|x|pts?|points?|lots?|shares?|contracts?|rs|inr|rupees'
const WRITTEN_UNIT =
  'k|K|L|[Ll]akhs?|[Ll]acs?|[Cc]r|[Cc]rores?|mn|bn|tn|thousand|million|billion|trillion|bps'
/** A figure in a sentence: three digits, a decimal, grouped digits, a percentage, a currency or a unit. */
const FIGURE = new RegExp(
  `\\p{Nd}{3,}|\\p{Nd}[.,]\\p{Nd}|\\p{Nd}\\s*%|(?:\\bRs\\.?|\\bINR|[₹$])\\s*\\p{Nd}|\\p{Nd}\\s*(?:${WRITTEN_UNIT})(?![\\p{L}\\p{Nd}])`,
  'u'
)
/** Text that is a number: `24,500.50`, `Rs 24k`, `(24.5)`. */
const NUMBER_FIRST = new RegExp(
  `^[\\s(+~<>\u2212-]*(?:(?:rs\\.?|inr|usd|[₹$])[\\s+\u2212-]*)?\\p{Nd}[\\p{Nd},.]*(?:%|(?:${UNIT})(?![\\p{L}\\p{Nd}])|(?!\\p{L}))`,
  'iu'
)
/** A figure's name that starts with its period, not a figure: `52-week high`. */
const PERIOD_NAME = /^\s*\p{Nd}+[\s-]?(?:day|week|wk|month|year|yr|w)[\s-]+\p{L}/iu
const NUMBER_ONLY = new RegExp(
  `^[(+~<>\u2212-]*(?:(?:rs\\.?|inr|usd|[₹$])[\\s+\u2212-]*)?\\p{Nd}[\\p{Nd},.]*(?:\\s*(?:%|${UNIT}))?\\)*$`,
  'iu'
)
/** What stands after a number that is a period, a rank or a setting, not a figure. */
const NOT_A_FIGURE_AFTER =
  '(?:[\\p{Nd}:/]|[.,]\\p{Nd}|[\\s-]?(?:days?|weeks?|months?|years?|yrs?|min(?:ute)?s?|hours?|hrs?|st|nd|rd|th|of|[sew]ma|dma|ma|periods?|bars?|positions?|orders?|trades?)\\b)'
/** A short number named as a market figure: `LTP 45`, `IV: 14`, `trading at 45`. */
const NAMED_FIGURE = new RegExp(
  '\\b(?:(?:ltp|cmp|vwap|oi|iv|pcr|p\\s?&\\s?l|pnl|mtm|price|spot|premium|close|bid|ask|delta|gamma|theta|vega|volume|entry|sl|stop[\\s-]?loss|support|resistance|target)[\\s:=(]{0,6}(?:(?:is|was|of|at|near|about|around|to)\\b)?' +
    '|(?:open|high|low)\\s*(?:[:=]|at\\b)' +
    '|(?:trad(?:es|ing|ed)|clos(?:es|ed|ing)|open(?:s|ed|ing)|quot(?:es|ed))\\s+(?:at|near|around)\\b)' +
    `[\\s:=]{0,6}[+\u2212-]?\\p{Nd}{1,2}(?!${NOT_A_FIGURE_AFTER})`,
  'iu'
)
const MONTH =
  '(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
const YEAR = '(?:199\\d|20[0-4]\\d)'
/** Dates, times and years, which are not figures: 2026-12-11, 11 Dec 2026, 30-DEC-26, Dec 11, 2026, 09:15, FY 2026. */
const DATES = new RegExp(
  [
    `\\b${YEAR}-(?:0[1-9]|1[0-2])(?:-\\d{2})?\\b`,
    `\\b\\d{1,2}[\\s-]?${MONTH}(?:[\\s,'-]*(?:${YEAR}|[0-4]\\d))?\\b`,
    `\\b${MONTH}[\\s,'-]*(?:\\d{1,2},?\\s+)?${YEAR}\\b`,
    `\\b(?:in|since|during|year|fy|cy|q[1-4]|h[12])\\s?${YEAR}\\b`,
    '\\b\\d{1,2}:\\d{2}\\b',
  ].join('|'),
  'gi'
)
/** A contract's trading symbol, e.g. NIFTY30DEC2624000CE or CRUDEOIL19JAN26FUT: a name, not a figure. */
const CONTRACTS = /\b[A-Z][A-Z0-9&-]*\d{2}[A-Z]{3}\d{2}[0-9.]*(?:CE|PE|FUT)\b/g
const COLOUR = /^#[0-9a-fA-F]{3,8}$/

function withoutNames(text: string): string {
  return COLOUR.test(text) ? '' : text.replace(CONTRACTS, '').replace(DATES, '')
}

/** Whether a sentence holds a figure. */
export function figureInProse(text: string): boolean {
  const rest = withoutNames(text)
  return FIGURE.test(rest) || NAMED_FIGURE.test(rest)
}

/** Whether text drawn where a figure belongs is one. */
export function isFigureText(text: string): boolean {
  const rest = withoutNames(text)
  return (NUMBER_FIRST.test(rest) && !PERIOD_NAME.test(rest)) || FIGURE.test(rest)
}

function isExpr(value: unknown): value is ExprNode {
  return (
    typeof value === 'object' &&
    value !== null &&
    !Array.isArray(value) &&
    EXPR_KINDS.has((value as ExprNode).k)
  )
}

function isElement(value: unknown): value is ElementNode {
  const node = value as ElementNode | null
  return (
    typeof node === 'object' &&
    node !== null &&
    node.type === 'element' &&
    typeof node.typeName === 'string' &&
    typeof node.props === 'object'
  )
}

const COMPARISONS = new Set(['==', '!=', '>', '<', '>=', '<='])
const SCALES = new Set(['*', '/', '%'])

/** Functions whose answer is a date, a colour or a choice, not a figure. */
const PASSES_NOTHING = new Set([
  'Action',
  'AddDays',
  'AddMonths',
  'FormatDate',
  'Includes',
  'MixColor',
  'Now',
  'StartOf',
  'Today',
])
/** Functions that count what they are given, so the count is written when what they count is. */
const COUNTS = new Set(['Count', 'DaysBetween', 'IndexOf', 'MonthsBetween'])
/** Functions that work a figure out of all their arguments. */
const WORKS_OUT = new Set(['Allocate', 'Change', 'Payment', 'Percent', 'Pow', 'Range', 'Sqrt'])
/** The arguments a function's answer can show as they are; one not listed shows its first. */
const PASSES_ON: Readonly<Record<string, readonly number[]>> = {
  Append: [0, 1],
  Clamp: [0, 1, 2],
  Concat: [0, 1],
  Default: [0, 1],
  Histogram: [0, 2, 3],
  Join: [0, 1],
  Lerp: [0, 1],
  Pad: [0, 2],
  Plural: [0, 1, 2],
  Prepend: [0, 1],
  Random: [0, 1],
  Replace: [0, 2],
  Toggle: [0, 1],
  Update: [0, 4],
}
/** Functions that answer objects with fields of their own, such as `@Stats(v).mean`. */
const NAMES_FIELDS = new Set(['Bucket', 'GroupBy', 'Histogram', 'Pivot', 'Stats'])

/** The arguments `node`, a call of `name`, can show as they are. */
function passedOn(name: string, args: readonly unknown[]): unknown[] {
  return (PASSES_ON[name] ?? [0]).map((at) => args[at])
}

/** Whether a factor only moves the unit of a read, or averages two: 100, 0.01, 2. */
function isPlainFactor(value: string | number): boolean {
  if (typeof value !== 'number' || value === 0) return false
  const size = Math.abs(value)
  return size === 2 || size === 0.5 || Number.isInteger(Number(Math.log10(size).toFixed(9)))
}

/** Stands in a phrase for a piece that is read or worked out. */
const NOT_WRITTEN = '\uFFFC'

/** What the loop variables of the enclosing `@Each` calls stand for. */
type Loops = ReadonlyMap<string, unknown>

interface Shown {
  value: string | number
  /** Written by `@Format`, so it is a figure however short. */
  formatted: boolean
}

interface Part {
  name: string
  props: Record<string, unknown>
  loops: Loops
}

/** How many values of one program are looked at before it is taken to hold a written figure. */
const MAX_STEPS = 50_000

class TooLarge extends Error {}

class Reader {
  readonly parts: Part[] = []
  private steps = 0
  private readonly components: ReadonlySet<string>
  private readonly state: Readonly<Record<string, unknown>>

  constructor(components: ReadonlySet<string>, state: Readonly<Record<string, unknown>>) {
    this.components = components
    this.state = state
  }

  private step() {
    this.steps += 1
    if (this.steps > MAX_STEPS) throw new TooLarge()
  }

  /** The written text and numbers `value` can show; the components inside it join `parts`. */
  shown(value: unknown, loops: Loops, formatted = false): Shown[] {
    this.step()
    if (typeof value === 'string' || typeof value === 'number') return [{ value, formatted }]
    if (typeof value !== 'object' || value === null) return []
    if (Array.isArray(value)) return value.flatMap((item) => this.shown(item, loops, formatted))
    if (isElement(value)) {
      this.parts.push({ name: value.typeName, props: value.props, loops })
      return []
    }
    if (isExpr(value)) return this.expression(value, loops, formatted)
    return Object.values(value).flatMap((item) => this.shown(item, loops, formatted))
  }

  private expression(node: ExprNode, loops: Loops, formatted: boolean): Shown[] {
    switch (node.k) {
      case 'Str':
      case 'Num':
        return this.shown(node.v, loops, formatted)
      case 'StateRef':
        return this.shown(this.state[String(node.n)], loops, formatted)
      case 'Ref':
        return this.shown(loops.get(String(node.n)), without(loops, String(node.n)), formatted)
      case 'Arr':
        return this.shown(node.els, loops, formatted)
      case 'Obj':
        return (node.entries as [string, unknown][]).flatMap(([, item]) =>
          this.shown(item, loops, formatted)
        )
      case 'UnaryOp':
        return node.op === '!' ? [] : this.shown(node.operand, loops, formatted)
      case 'BinOp':
        return this.operation(node, loops, formatted)
      case 'Ternary':
        return [
          ...this.shown(node.then, loops, formatted),
          ...this.shown(node.else, loops, formatted),
        ]
      case 'Member':
        return this.field(node.obj, String(node.field), loops, formatted)
      case 'Index':
        return this.shown(node.obj, loops, formatted)
      case 'Comp':
        return this.call(node, loops, formatted)
      default:
        return []
    }
  }

  private operation(node: ExprNode, loops: Loops, formatted: boolean): Shown[] {
    const op = String(node.op)
    if (COMPARISONS.has(op)) return []
    if (op === '&&') return this.shown(node.right, loops, formatted)
    if (op === '+') {
      const joined = this.joined(node, loops)
      if (joined !== undefined) return [{ value: joined, formatted }]
    }
    if (SCALES.has(op)) return this.workedOut([node.left, node.right], loops, formatted)
    return this.shown([node.left, node.right], loops, formatted)
  }

  /** What a product, a ratio or a formula of `values` shows: beside a read, a plain factor is not a figure. */
  private workedOut(values: readonly unknown[], loops: Loops, formatted: boolean): Shown[] {
    const read = values.map((value) => this.reads(value, loops))
    return values.flatMap((value, at) => {
      const shown = this.shown(value, loops, formatted)
      if (read[at] || !read.includes(true)) return shown
      return shown.filter((factor) => !isPlainFactor(factor.value))
    })
  }

  /** The text or sum of literals and `$variables` joined by `+`, or undefined when it reads anything. */
  private joined(value: unknown, loops: Loops): string | number | undefined {
    this.step()
    if (typeof value === 'string' || typeof value === 'number') return value
    if (!isExpr(value)) return undefined
    if (value.k === 'Str' || value.k === 'Num') return value.v as string | number
    if (value.k === 'StateRef') {
      const held = this.state[String(value.n)]
      return typeof held === 'string' || typeof held === 'number' ? held : undefined
    }
    if (value.k !== 'BinOp' || value.op !== '+') return undefined
    const left = this.joined(value.left, loops)
    const right = this.joined(value.right, loops)
    if (left === undefined || right === undefined) return undefined
    return typeof left === 'number' && typeof right === 'number' ? left + right : `${left}${right}`
  }

  private call(node: ExprNode, loops: Loops, formatted: boolean): Shown[] {
    const name = String(node.name)
    const args = (node.args ?? []) as unknown[]
    if (!node.fn && this.components.has(name)) {
      const props = (node.mappedProps ?? {}) as Record<string, unknown>
      this.parts.push({ name, props, loops })
      return []
    }
    if (name === 'Each') return this.shown(args[2], inLoop(args, loops), formatted)
    if (PASSES_NOTHING.has(name)) return []
    if (COUNTS.has(name)) {
      return args.some((arg) => this.reads(arg, loops)) ? [] : [{ value: 0, formatted }]
    }
    if (WORKS_OUT.has(name)) return this.workedOut(args, loops, formatted)
    return this.shown(passedOn(name, args), loops, formatted || name === 'Format')
  }

  /** What `value.key` can show: that field of an object, or of each object in a list. */
  private field(value: unknown, key: string, loops: Loops, formatted: boolean): Shown[] {
    this.step()
    if (typeof value !== 'object' || value === null || isElement(value)) return []
    if (Array.isArray(value))
      return value.flatMap((item) => this.field(item, key, loops, formatted))
    if (!isExpr(value)) {
      return this.shown((value as Record<string, unknown>)[key], loops, formatted)
    }
    switch (value.k) {
      case 'Obj':
        return (value.entries as [string, unknown][])
          .filter(([name]) => name === key)
          .flatMap(([, item]) => this.shown(item, loops, formatted))
      case 'StateRef':
        return this.field(this.state[String(value.n)], key, loops, formatted)
      case 'Ref':
        return this.field(
          loops.get(String(value.n)),
          key,
          without(loops, String(value.n)),
          formatted
        )
      case 'RuntimeRef':
        return []
      case 'Member':
        return this.field(value.obj, key, loops, formatted)
      case 'Comp':
        return this.fieldOfCall(value, key, loops, formatted)
      default:
        return ['els', 'obj', 'left', 'right', 'then', 'else'].flatMap((part) =>
          this.field(value[part], key, loops, formatted)
        )
    }
  }

  private fieldOfCall(node: ExprNode, key: string, loops: Loops, formatted: boolean): Shown[] {
    const name = String(node.name)
    const args = (node.args ?? []) as unknown[]
    if (name === 'Each') return this.field(args[2], key, inLoop(args, loops), formatted)
    if (NAMES_FIELDS.has(name)) return this.shown(passedOn(name, args), loops, formatted)
    if (name === 'Update') {
      return [
        ...this.field(args[0], key, loops, formatted),
        ...this.shown(args[4], loops, formatted),
      ]
    }
    return this.field(passedOn(name, args), key, loops, formatted)
  }

  /** The text a prop joins from its pieces, with a mark where a piece is not written out. */
  phrase(value: unknown): string {
    if (typeof value === 'string' || typeof value === 'number') return String(value)
    if (Array.isArray(value)) return value.map((piece) => this.phrase(piece)).join('')
    if (!isExpr(value)) return NOT_WRITTEN
    if (value.k === 'Str' || value.k === 'Num') return String(value.v)
    if (value.k === 'StateRef') return this.phrase(this.state[String(value.n)])
    if (value.k === 'Arr') return this.phrase(value.els)
    if (value.k === 'BinOp' && value.op === '+') return this.phrase([value.left, value.right])
    return NOT_WRITTEN
  }

  /** Whether a Query's answer reaches the value. */
  private reads(value: unknown, loops: Loops): boolean {
    this.step()
    if (Array.isArray(value)) return value.some((item) => this.reads(item, loops))
    if (!isExpr(value)) return false
    if (value.k === 'RuntimeRef') return true
    if (value.k === 'Ref') {
      return this.reads(loops.get(String(value.n)), without(loops, String(value.n)))
    }
    if (value.k === 'BinOp' && COMPARISONS.has(String(value.op))) return false
    return ['els', 'obj', 'operand', 'left', 'right', 'then', 'else', 'args'].some((part) =>
      this.reads(value[part], loops)
    )
  }
}

/** The loops around what an `@Each` call draws for each item. */
function inLoop([listed, variable]: readonly unknown[], loops: Loops): Loops {
  const name = isExpr(variable) ? String(variable.n ?? variable.v) : ''
  return new Map([...loops, [name, listed]])
}

function without(loops: Loops, name: string): Loops {
  const rest = new Map(loops)
  rest.delete(name)
  return rest
}

function isWritten(part: Part, prop: string, { value, formatted }: Shown): boolean {
  const figure =
    formatted || (FIGURE_PROPS.has(prop) && !(prop === 'value' && CONTROLS.has(part.name)))
  if (typeof value === 'number') {
    return (
      Number.isFinite(value) &&
      (figure || figureInProse(String(value)) || (SHOWN_TEXT.has(prop) && isAlone(part, prop)))
    )
  }
  if (figure) return isFigureText(value)
  return SHOWN_TEXT.has(prop) ? isFigurePhrase(value) : figureInProse(value)
}

function isFigurePhrase(text: string): boolean {
  return figureInProse(text) || NUMBER_ONLY.test(text.trim())
}

/** Whether a prop is one value, not text joined from pieces. */
function isAlone(part: Part, prop: string): boolean {
  const value = part.props[prop]
  return !Array.isArray(value) && !(isExpr(value) && (value.k === 'BinOp' || value.k === 'Arr'))
}

export interface ViewProgram {
  root: ElementNode | null
  /** A root that is an expression, `$tab == "a" ? one : two`. */
  rootExpression?: unknown
  components: ReadonlySet<string>
}

/** Reads a view's programs with the library that draws them. */
export function programReader(library: Library): (markup: string) => ViewProgram {
  const schema = library.toJSONSchema()
  const parser = createParser(schema, library.root)
  const components = new Set(Object.keys(library.components))
  return (markup) => {
    const { root, rootExpression } = parser.parse(markup)
    return { root, rootExpression, components }
  }
}

/**
 * Whether a figure the view can show was written into it rather than read.
 *
 * @param program - The parsed program.
 * @param state - Each `$variable`'s current value, keyed by its name with the `$`.
 */
export function writesFigures(
  program: ViewProgram,
  state: Readonly<Record<string, unknown>>
): boolean {
  const reader = new Reader(program.components, state)
  try {
    reader.shown(program.root ?? program.rootExpression, new Map())
    for (let at = 0; at < reader.parts.length; at += 1) {
      const part = reader.parts[at]
      if (NOT_DRAWN.has(part.name)) continue
      for (const [prop, value] of Object.entries(part.props)) {
        if (reader.shown(value, part.loops).some((shown) => isWritten(part, prop, shown))) {
          return true
        }
        if (SHOWN_TEXT.has(prop) && isFigurePhrase(reader.phrase(value))) return true
      }
    }
  } catch (error) {
    if (error instanceof TooLarge) return true
    throw error
  }
  return false
}

/** Enough of a library to tell which component a program's root names. */
const ROOTS: Schema = {
  properties: { Dashboard: {} },
  $defs: { Dashboard: { properties: { children: {} } } },
}
const rootParser = createParser(ROOTS)

/** Whether a program's root names the dashboard library's `Dashboard`, by the renderer's own parse. */
export function isDashboardProgram(markup: string): boolean {
  if (!markup.includes('Dashboard')) return false
  return rootParser.parse(markup).root?.typeName === 'Dashboard'
}

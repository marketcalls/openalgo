/**
 * Which figures of a view its author wrote, rather than read with a Query.
 *
 * Security invariant: a number nobody read must never look as if it was, so
 * only a Query's answer counts as read. A literal, a `$variable`'s value, one
 * branch of a choice, a fallback beside a read, an argument a function passes
 * on and a factor a read is worked on with are all written. A number that only
 * decides (a condition, a row index, the decimals of a format, the bounds of a
 * picker) shows nothing of its own, and a power of ten or a half only moves the
 * unit of a read or averages two, so neither counts.
 *
 * `services/agent/written_figures.py` answers the same question on the server,
 * and `test/fixtures/agent_views/typed_figures.json` holds both to the same
 * cases.
 */

import { createParser, type ElementNode, type Library } from '@openuidev/react-lang'
import { componentParameters, type ParameterHolds } from './componentParameters.ts'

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

/** Cited pages: an address or a title is not a figure of the view. */
const NOT_DRAWN = new Set(['WebSources'])

const UNIT =
  'k|m|l|b|t|bn|mn|tn|cr|crores?|lakhs?|lacs?|thousand|million|billion|trillion|bps|x|pts?|points?|lots?|shares?|contracts?|rs|inr|rupees'
const WRITTEN_UNIT =
  'k|K|L|[Ll]akhs?|[Ll]acs?|[Cc]r|[Cc]rores?|mn|bn|tn|thousand|million|billion|trillion|bps'
/** A number written with a power of ten: `1e5`. */
const POWER_OF_TEN =
  '(?<![\\p{L}\\p{Nd}])\\p{Nd}+(?:\\.\\p{Nd}+)?[eE][+-]?\\p{Nd}+(?![\\p{L}\\p{Nd}])'
/** A figure in a sentence: three digits, a decimal, grouped digits, a percentage, a currency or a unit. */
const FIGURE = new RegExp(
  `${POWER_OF_TEN}|\\p{Nd}{3,}|\\p{Nd}[.,]\\p{Nd}|\\p{Nd}\\s*%|(?:\\bRs\\.?|\\bINR|[₹$])\\s*\\p{Nd}|\\p{Nd}\\s*(?:${WRITTEN_UNIT})(?![\\p{L}\\p{Nd}])`,
  'u'
)
/** Text that is a number: `24,500.50`, `Rs 24k`, `(24.5)`. */
const NUMBER_FIRST = new RegExp(
  `^[\\s(+~<>\u2212-]*(?:(?:rs\\.?|inr|usd|[₹$])[\\s+\u2212-]*)?\\.?\\p{Nd}[\\p{Nd},.]*(?:%|(?:${UNIT})(?![\\p{L}\\p{Nd}])|(?!\\p{L}))`,
  'iu'
)
/** A figure's name that starts with its period, not a figure: `52-week high`. */
const PERIOD_NAME = /^\s*\p{Nd}+[\s-]?(?:day|week|wk|month|year|yr|w)[\s-]+\p{L}/iu
const NUMBER_ONLY = new RegExp(
  `^[(+~<>\u2212-]*(?:(?:rs\\.?|inr|usd|[₹$])[\\s+\u2212-]*)?\\p{Nd}[\\p{Nd},.]*(?:\\s*(?:%|${UNIT}))?\\)*$`,
  'iu'
)
/** The bars of a chart, in minutes or months, not millions: `5m`, `3M`. */
const TIMEFRAME = /^(?:\p{Nd}{1,3}\s?m|(?:1|3|6|9|12)\s?M)$/u
/** What stands after a number that is a period, a rank or a setting, not a figure. */
const NOT_A_FIGURE_AFTER =
  '(?:[\\p{Nd}:/]|[.,]\\p{Nd}|[\\s-]?(?:days?|weeks?|months?|years?|yrs?|min(?:ute)?s?|hours?|hrs?|st|nd|rd|th|of|[sew]ma|dma|ma|periods?|bars?|positions?|orders?|trades?)\\b)'
const PRICE_WORD =
  '(?:ltp|cmp|vwap|oi|iv|pcr|p\\s?&\\s?l|pnl|mtm|price|spot|premium|close|bid|ask|delta|gamma|theta|vega|volume|entry|sl|stop[\\s-]?loss|support|resistance|target)'
const TRADED = '(?:trad(?:es|ing|ed)|clos(?:es|ed|ing)|open(?:s|ed|ing)|quot(?:es|ed))'
/** A short number named as a market figure: `LTP 45`, `IV: 14`, `trading at 45`. */
const NAMED_FIGURE = new RegExp(
  `\\b(?:${PRICE_WORD}[\\s:=(]{0,6}(?:(?:is|was|of|at|near|about|around|to)\\b)?` +
    '|(?:open|high|low)\\s*(?:[:=]|at\\b)' +
    `|${TRADED}\\s+(?:at|near|around)\\b)` +
    `[\\s:=]{0,6}[+\u2212-]?\\p{Nd}{1,2}(?!${NOT_A_FIGURE_AFTER})`,
  'iu'
)
const MONTH =
  '(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
const YEAR = '(?:199\\d|20\\d\\d)'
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
const YEAR_ONLY = new RegExp(`^${YEAR}$`)
const MAY_BE_YEAR = new RegExp(`(?<!\\d)${YEAR}(?!\\d)`)
/** The dates of shown text, in which any capitalised word before a year passes for its month: `Budget 2026`. */
const DATED_YEARS =
  /\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\s+[A-Z][a-z]{2,8}\s+\d{4}\b|\b[A-Z][a-z]{2,8}\s+(?:\d{1,2},?\s+)?\d{4}\b/g
const BARE_YEAR = new RegExp(`(?<![\\p{L}\\p{Nd}])${YEAR}(?![\\p{L}\\p{Nd}])`, 'gu')
/** What makes the number after it a price, a quantity or a strike, not a year: `LTP`, `at`, `Rs`. */
const VALUE_BEFORE = new RegExp(
  `(?:\\p{Nd}[.,]|(?:^|[\\s(])[\\u2212-]|[₹$+<>~=]\\s*|(?<![\\p{L}\\p{Nd}])(?:rs\\.?|inr|usd|${PRICE_WORD}(?:\\s+(?:is|was|of|to))?|open|high|low|strike|qty|quantity|buy|sell|bought|sold|${TRADED}|at|near|about|around|above|below)[\\s:=(#+\\u2212-]*)$`,
  'iu'
)
const VALUE_AFTER = new RegExp(
  `^(?:[.,]\\p{Nd}|\\s?(?:%|(?:${UNIT}|ce|pe|calls?|puts?)(?![\\p{L}\\p{Nd}]))|[\\s:=()-]*(?:open|high|low|strike|${PRICE_WORD})(?![\\p{L}\\p{Nd}]))`,
  'iu'
)
/** A contract's trading symbol, e.g. NIFTY30DEC2624000CE or CRUDEOIL19JAN26FUT: a name, not a figure. */
const CONTRACTS = /\b[A-Z][A-Z0-9&-]*\d{2}[A-Z]{3}\d{2}[0-9.]*(?:CE|PE|FUT)\b/g
const COLOUR = /^#[0-9a-fA-F]{3,8}$/
/**
 * An index named by how many shares it holds, or an average named by its
 * period: NIFTY 500, S&P BSE 500, 200 DMA, 50-day moving average.
 */
const INDEXES_AND_AVERAGES = new RegExp(
  [
    '(?<!\\bbank\\s)\\bnifty(?:\\s(?:next|midcap|smallcap|largemidcap|midsmallcap|microcap|alpha|quality))*\\s(?:50|100|150|200|250|400|500)',
    '\\bbse\\s(?:100|200|500|(?:150|250|400)\\s(?:large|mid|small)+cap)',
    '\\bs&p\\s(?:bse\\s)?(?:100|200|400|500|600)',
    '\\b(?:nasdaq\\s100|ftse\\s(?:100|250)|nikkei\\s225|kospi\\s200|asx\\s200|csi\\s300|stoxx\\s600|russell\\s[123]000)',
    '\\b\\d{1,3}[\\s-]?(?:(?:day|week)[\\s-]?)?(?:[sewd]?ma|dema|tema)s?',
    '\\b\\d{1,3}[\\s-](?:day|week)[\\s-](?:simple\\s|exponential\\s|weighted\\s)?(?:moving\\s)?(?:average|avg)',
  ]
    .map(
      (name) => `${name}(?![\\p{L}\\p{Nd}]|[.,]\\p{Nd}|\\s*(?:%|(?:${UNIT})(?![\\p{L}\\p{Nd}])))`
    )
    .join('|'),
  'giu'
)
/** A number of one or two digits standing alone or with its unit: `about 14`, `near 22x`. */
const SHORT_NUMBER = new RegExp(
  `(?<![\\p{L}\\p{Nd}][-+/]?)\\p{Nd}{1,2}(?:(\\s*(?:${UNIT}))(?![\\p{L}\\p{Nd}])|(?![\\p{L}\\p{Nd}]))`,
  'giu'
)
/** What stands before a short number that is part of a name: `Leg 2`, `NIFTY 50`, `1 of 5`. */
const NUMBERED_NAME =
  /(?:(?<![\p{L}\p{Nd}])(?:account|basket|batch|bottom|bucket|cac|case|category|chapter|class|day|dax|dow|expiry|fund|group|item|leg|midcap|model|month|nifty(?:\s+next)?|no|option|part|phase|plan|portfolio|quarter|region|scenario|section|sensex|series|set|site|slot|smallcap|stage|step|stoxx|strategy|team|tier|top|type|v|version|week|year|zone)|\p{Nd}\s+of)[\s.#]*$/iu
/** What stands after a short number that names a period: `Rolling 20 day average`. */
const PERIOD_AFTER =
  /^[\s-]?(?:(?:day|week|wk|month|year|yr|w|bar|period)[\s-]+\p{L}|(?:[sew]ma|dma|ma)(?!\p{L}))/iu

function withoutNames(text: string): string {
  return COLOUR.test(text) ? '' : text.replace(CONTRACTS, '').replace(DATES, '')
}

/** `text` without the years that name a period: `Budget 2026`, not `LTP 2026`. */
function withoutYears(text: string): string {
  return text.replace(BARE_YEAR, (year, at: number) =>
    VALUE_BEFORE.test(text.slice(0, at)) || VALUE_AFTER.test(text.slice(at + year.length))
      ? year
      : ''
  )
}

/** Whether text holds a number from 1990 to 2099 outside a date, as likely a price as a year: `Airtel: 2050`. */
function holdsLooseYear(text: string): boolean {
  if (COLOUR.test(text)) return false
  return MAY_BE_YEAR.test(text.replace(CONTRACTS, '').replace(DATED_YEARS, ''))
}

function withoutIndexesAndAverages(text: string): string {
  return text.replace(INDEXES_AND_AVERAGES, '')
}

function hasShortFigure(text: string): boolean {
  return [...text.matchAll(SHORT_NUMBER)].some(
    (number) =>
      number[1] !== undefined ||
      (!NUMBERED_NAME.test(text.slice(0, number.index)) &&
        !PERIOD_AFTER.test(text.slice(number.index + number[0].length)))
  )
}

/** Whether a title or the label of an axis or a column holds a figure. A year names what is under it. */
export function figureInTitle(text: string): boolean {
  return holdsFigure(withoutIndexesAndAverages(text))
}

/** Whether a sentence holds a figure. */
export function figureInProse(text: string): boolean {
  return proseHoldsFigure(withoutIndexesAndAverages(text))
}

function proseHoldsFigure(text: string): boolean {
  return holdsLooseYear(text) || holdsFigure(text)
}

function holdsFigure(text: string): boolean {
  const rest = withoutYears(withoutNames(text))
  return FIGURE.test(rest) || NAMED_FIGURE.test(rest)
}

/** Whether text drawn where a figure belongs is one, or holds one: `about 14`. */
export function isFigureText(text: string): boolean {
  const rest = withoutNames(text)
  return (
    (NUMBER_FIRST.test(rest) && !PERIOD_NAME.test(rest)) ||
    FIGURE.test(rest) ||
    NAMED_FIGURE.test(rest) ||
    hasShortFigure(rest)
  )
}

/** {@link isFigureText} for a table's cell, whose words can name a year: `Budget 2026`. */
function isFigureCell(text: string): boolean {
  return holdsLooseYear(text) || isFigureText(withoutYears(withoutNames(text)))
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
/** Functions that answer one item of the list they are given. */
const PICKS_ITEM = new Set(['First', 'Last'])
/** Functions whose arguments after the first go into the list as items. */
const ADDS_ITEM = new Set(['Append', 'Pad', 'Prepend', 'Toggle'])
/** Functions that answer objects with fields of their own, such as `@Stats(v).mean`. */
const NAMES_FIELDS = new Set(['Bucket', 'GroupBy', 'Histogram', 'Pivot', 'Stats'])

/** Whether a factor only moves the unit of a read, or averages two: 100, 0.01, 2. */
function isPlainFactor(value: string | number): boolean {
  if (typeof value !== 'number') return false
  const size = Math.abs(value)
  return size === 2 || size === 0.5 || Number.isInteger(Number(Math.log10(size).toFixed(9)))
}

/** Stands in a phrase for a piece that is read or worked out. */
const NOT_WRITTEN = '\uFFFC'

/** What the variable of an `@Each` stands for: an item of `listed`, read with the loops around the call. */
interface Loop {
  listed: unknown
  around: Loops
}
/** The variables of the enclosing `@Each` calls. */
type Loops = ReadonlyMap<string, Loop>

/** An index into a value: the entry it names, or null when only the drawn view knows it. */
interface At {
  at: string | null
}
/** Follows an option to the text it is drawn as: its label, or its value when it has none. */
const OPTION = 'option text'
/** The fields and indexes still to follow into a value: `.quote[0].ltp`. */
type Path = readonly (string | At)[]
const ANY: At = { at: null }

/** A value to look into, the loops around it and the path left in it. */
type Inside = readonly [value: unknown, loops: Loops, path: Path]

/**
 * `path` as one item of a list is followed. A field of a list is that field of
 * every item, so the first index picks an item wherever it stands:
 * `rows.quote[0].ltp` is `quote.ltp` of a row.
 */
function inItem(path: Path): Path {
  const at = path.findIndex((step) => typeof step !== 'string')
  return at < 0 ? path : [...path.slice(0, at), ...path.slice(at + 1)]
}

/** Whether `path` ends in the length of the list it is followed into. */
function countsItems(path: Path): boolean {
  for (const step of path) {
    if (typeof step !== 'string') return false
    if (step === 'length') return true
  }
  return false
}

function indexKey(index: unknown): string | null {
  if (typeof index === 'string' || typeof index === 'number') return String(index)
  return isExpr(index) && (index.k === 'Str' || index.k === 'Num') ? String(index.v) : null
}

function itemsOf(value: unknown): unknown[] | undefined {
  if (Array.isArray(value)) return value
  return isExpr(value) && value.k === 'Arr' ? (value.els as unknown[]) : undefined
}

/** The fields of an object, written in the program or held by a `$variable`. */
function entriesOf(value: unknown): [string, unknown][] | undefined {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return undefined
  if (!isExpr(value)) return Object.entries(value)
  return value.k === 'Obj' ? (value.entries as [string, unknown][]) : undefined
}

interface Shown {
  value: string | number
  /** Written by `@Format`, so it is a figure however short. */
  formatted: boolean
  /** Put together with `+`, so a number in it may be a value beside a name. */
  joined?: boolean
}

interface Part {
  name: string
  props: Record<string, unknown>
  loops: Loops
  /** The height of the drawing it is in, in the drawing's own units. */
  frame?: number
}

/** How many values of one program are looked at before it is taken to hold a written figure. */
const MAX_STEPS = 50_000

class TooLarge extends Error {}

class Reader {
  readonly parts: Part[] = []
  private steps = 0
  private frame?: number
  private readonly components: Components
  private readonly state: Readonly<Record<string, unknown>>

  constructor(components: Components, state: Readonly<Record<string, unknown>>) {
    this.components = components
    this.state = state
  }

  private step() {
    this.steps += 1
    if (this.steps > MAX_STEPS) throw new TooLarge()
  }

  /** The written text and numbers `value` can show at `path`; the components inside it join `parts`. */
  shown(value: unknown, loops: Loops, formatted = false, path: Path = []): Shown[] {
    this.step()
    if (typeof value === 'string' || typeof value === 'number') {
      if (typeof value === 'string' && countsItems(path)) return [{ value: 0, formatted }]
      const isField = path.some((step) => typeof step === 'string' && step !== OPTION)
      return isField ? [] : [{ value, formatted }]
    }
    if (typeof value !== 'object' || value === null) return []
    if (isElement(value)) return this.component(value.typeName, value.props, loops, path)
    const items = itemsOf(value)
    if (items && countsItems(path)) return this.counted(items, loops, formatted)
    if (isExpr(value)) {
      if (value.k === 'Str' || value.k === 'Num') return this.shown(value.v, loops, formatted, path)
      if (value.k === 'BinOp') return this.operation(value, loops, formatted, path)
      if (value.k === 'Comp') return this.call(value, loops, formatted, path)
    }
    return this.inside(value, loops, path).flatMap(([part, around, left]) =>
      this.shown(part, around, formatted, left)
    )
  }

  /** What a list, an object, a name or a choice shows at `path`. */
  private inside(value: object, loops: Loops, path: Path): Inside[] {
    const items = itemsOf(value)
    if (items) return items.map((item) => [item, loops, inItem(path)])
    const entries = entriesOf(value)
    if (entries) {
      const [step, ...left] = path
      const drawnAs = entries.some(([name]) => name === 'label') ? 'label' : 'value'
      const key = typeof step === 'object' ? step.at : step === OPTION ? drawnAs : step
      return entries
        .filter(([name]) => key === undefined || key === null || name === key)
        .map(([, entry]) => [entry, loops, left])
    }
    const node = value as ExprNode
    switch (node.k) {
      case 'StateRef':
        return [[this.state[String(node.n)], loops, path]]
      case 'Ref': {
        const loop = loops.get(String(node.n))
        return loop ? [[loop.listed, loop.around, [ANY, ...path]]] : []
      }
      case 'Member':
        return [[node.obj, loops, [String(node.field), ...path]]]
      case 'Index':
        return [[node.obj, loops, [{ at: indexKey(node.index) }, ...path]]]
      case 'UnaryOp':
        return node.op === '!' ? [] : [[node.operand, loops, path]]
      case 'Ternary':
        return [
          [node.then, loops, path],
          [node.else, loops, path],
        ]
      default:
        return []
    }
  }

  /** A drawn part shows its own figures; read as an object, `card.props.value`, it shows its props. */
  private component(
    name: string,
    props: Record<string, unknown>,
    loops: Loops,
    path: Path
  ): Shown[] {
    if (path.length > 0) return this.shown(Object.values(props), loops)
    this.parts.push({ name, props, loops, frame: this.frame })
    return []
  }

  /** Reads on inside `part`: the parts found next are drawn in its frame. */
  enter({ name, props, loops, frame }: Part) {
    if (name !== 'Svg') {
      this.frame = frame
      return
    }
    const boxes = this.shown(props.viewBox, loops)
    const [box] = boxes
    this.frame =
      boxes.length === 1
        ? Number(
            String(box.value)
              .trim()
              .split(/[\s,]+/)[3]
          )
        : undefined
  }

  /** How many items a list holds, written when the items are. */
  private counted(items: readonly unknown[], loops: Loops, formatted: boolean): Shown[] {
    return items.some((item) => this.reads(item, loops)) ? [] : [{ value: 0, formatted }]
  }

  private operation(node: ExprNode, loops: Loops, formatted: boolean, path: Path): Shown[] {
    const op = String(node.op)
    if (COMPARISONS.has(op)) return []
    if (op === '&&') return this.shown(node.right, loops, formatted, path)
    if (op === '+') {
      const joined = this.joined(node)
      if (joined !== undefined) return [{ value: joined, formatted, joined: true }]
    }
    if (SCALES.has(op)) return this.workedOut([node.left, node.right], loops, formatted, op === '%')
    return [node.left, node.right].flatMap((side) => this.shown(side, loops, formatted, path))
  }

  /**
   * What a product, a ratio or a formula of `values` shows: beside a read, a
   * plain factor is not a figure. A remainder can be its first value as it is.
   */
  private workedOut(
    values: readonly unknown[],
    loops: Loops,
    formatted: boolean,
    isRemainder = false
  ): Shown[] {
    const read = values.map((value) => this.reads(value, loops))
    return values.flatMap((value, at) => {
      const shown = this.shown(value, loops, formatted)
      if (read[at] || !read.includes(true) || (isRemainder && at === 0)) return shown
      return shown.filter((factor) => !isPlainFactor(factor.value))
    })
  }

  /** What a name, a field or an index of a written value stands for, or `value` itself. */
  private settled(value: unknown): unknown {
    this.step()
    if (!isExpr(value)) return value
    if (value.k === 'StateRef') return this.state[String(value.n)]
    if (value.k !== 'Member' && value.k !== 'Index') return value
    const holder = this.settled(value.obj)
    const key = value.k === 'Member' ? String(value.field) : indexKey(value.index)
    if (key === null) return value
    const found =
      value.k === 'Index' && itemsOf(holder)
        ? itemsOf(holder)?.[Number(key)]
        : new Map(entriesOf(holder)).get(key)
    return found === undefined ? value : this.settled(found)
  }

  /** The text or sum of literals and `$variables` joined by `+`, or undefined when it reads anything. */
  private joined(part: unknown): string | number | undefined {
    const value = this.settled(part)
    if (typeof value === 'string' || typeof value === 'number') return value
    if (!isExpr(value)) return undefined
    if (value.k === 'Str' || value.k === 'Num') return value.v as string | number
    if (value.k !== 'BinOp' || value.op !== '+') return undefined
    const left = this.joined(value.left)
    const right = this.joined(value.right)
    if (left === undefined || right === undefined) return undefined
    return typeof left === 'number' && typeof right === 'number' ? left + right : `${left}${right}`
  }

  private call(node: ExprNode, loops: Loops, formatted: boolean, path: Path): Shown[] {
    const name = String(node.name)
    const args = (node.args ?? []) as unknown[]
    if (!node.fn && this.components.has(name)) {
      return this.component(name, (node.mappedProps ?? {}) as Record<string, unknown>, loops, path)
    }
    if (PASSES_NOTHING.has(name)) return []
    if (COUNTS.has(name)) return this.counted(args, loops, formatted)
    if (WORKS_OUT.has(name)) return this.workedOut(args, loops, formatted)
    return this.passedOn(name, args, loops, path).flatMap(([part, around, left]) =>
      this.shown(part, around, formatted || name === 'Format', left)
    )
  }

  /** The arguments a call of `name` can show as they are, with the path left in each. */
  private passedOn(name: string, args: readonly unknown[], loops: Loops, path: Path): Inside[] {
    if (name === 'Each') return [[args[2], inLoop(args, loops), inItem(path)]]
    return (PASSES_ON[name] ?? [0]).map((at) => {
      if (NAMES_FIELDS.has(name) || (name === 'Update' && at > 0)) return [args[at], loops, []]
      if (PICKS_ITEM.has(name)) return [args[at], loops, [ANY, ...path]]
      return [args[at], loops, ADDS_ITEM.has(name) && at > 0 ? inItem(path) : path]
    })
  }

  /**
   * The texts a prop joins from its pieces, one for each row of its longest
   * written piece, with a mark where a piece is only read or is a part, which
   * is not counted again.
   */
  phrases(value: unknown, loops: Loops): string[] {
    const found = this.parts.length
    const pieces = this.pieces(value, loops)
    this.parts.length = found
    const rows = Math.max(0, ...pieces.map((piece) => piece.length))
    return Array.from({ length: rows }, (_, row) =>
      pieces.map((piece) => piece[row] ?? piece[0] ?? NOT_WRITTEN).join('')
    )
  }

  private pieces(value: unknown, loops: Loops): string[][] {
    const items = itemsOf(value)
    if (items) return items.flatMap((item) => this.pieces(item, loops))
    if (isExpr(value) && value.k === 'BinOp' && value.op === '+') {
      return [...this.pieces(value.left, loops), ...this.pieces(value.right, loops)]
    }
    return [
      this.shown(value, loops).map((shown) =>
        typeof shown.value === 'string' && !shown.joined
          ? withoutIndexesAndAverages(shown.value)
          : String(shown.value)
      ),
    ]
  }

  /** Whether a Query's answer reaches the value at `path`. */
  private reads(value: unknown, loops: Loops, path: Path = []): boolean {
    this.step()
    if (typeof value !== 'object' || value === null || isElement(value)) return false
    const items = itemsOf(value)
    if (items && countsItems(path)) return items.some((item) => this.reads(item, loops))
    if (isExpr(value)) {
      if (value.k === 'RuntimeRef') return true
      // A list named as its own loop's variable stays a name, which the runtime looks up as a Query.
      if (value.k === 'Ref' && !loops.has(String(value.n))) return true
      if (value.k === 'BinOp') {
        if (COMPARISONS.has(String(value.op))) return false
        if (value.op === '&&') return this.reads(value.right, loops, path)
        return [value.left, value.right].some((side) => this.reads(side, loops, path))
      }
      if (value.k === 'Comp') return this.callReads(value, loops, path)
    }
    return this.inside(value, loops, path).some((part) => this.reads(...part))
  }

  private callReads(node: ExprNode, loops: Loops, path: Path): boolean {
    const args = (node.args ?? []) as unknown[]
    if (path.length === 0) return args.some((arg) => this.reads(arg, loops))
    return this.passedOn(String(node.name), args, loops, path).some((part) => this.reads(...part))
  }
}

/**
 * The loops around what an `@Each` call draws for each item. lang-core 1.3 puts
 * an item into the whole of its loop's template first, so in loops that share a
 * variable the item of the outermost one is drawn.
 */
function inLoop([listed, variable]: readonly unknown[], loops: Loops): Loops {
  const name = isExpr(variable) ? String(variable.n ?? variable.v) : ''
  return loops.has(name) ? loops : new Map([...loops, [name, { listed, around: loops }]])
}

/** Parameters that hold titles and the labels of an axis or a column, where a year is a name. */
const TITLES = new Set([
  'afterLabel',
  'at',
  'beforeLabel',
  'cohorts',
  'columns',
  'forecastFrom',
  'labels',
  'name',
  'periods',
  'rows',
  'sizeLabel',
  'subtitle',
  'title',
  'valueLabel',
  'xLabel',
  'yLabel',
])
/** Parameters that list what a picker offers or marks. */
const OPTION_LISTS = new Set(['marks', 'options'])
/** What a format writes beside every number. */
const AFFIXES = ['prefix', 'suffix']

function isTitle(part: Part, prop: string): boolean {
  if (part.name === 'Title') return prop === 'text'
  if (part.name === 'Column' && prop === 'label') return true
  return TITLES.has(prop) && part.name !== 'ListItem'
}

function isWritten(
  part: Part,
  prop: string,
  holds: ParameterHolds | undefined,
  { value, formatted, joined }: Shown
): boolean {
  if (holds === 'size') return false
  const figure = formatted || holds === 'figure' || holds === 'place'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return false
    if (figure) return true
    // A rectangle as tall as its drawing is the background, not a bar.
    if (holds === 'level') return value !== part.frame && FIGURE.test(String(value))
    if (holds === 'options') return false
    if (holds === 'text') return figureInTitle(String(value)) || isAlone(part, prop)
    return isTitle(part, prop) ? figureInTitle(String(value)) : figureInProse(String(value))
  }
  if (figure) return prop === 'rows' ? isFigureCell(value) : isFigureText(value)
  const text = joined ? value : withoutIndexesAndAverages(value)
  if (holds === 'text') return isFigurePhrase(part, prop, text)
  return isTitle(part, prop) ? holdsFigure(text) : proseHoldsFigure(text)
}

/** Whether words of their own, drawn by `prop`, hold a figure or are one. */
function isFigurePhrase(part: Part, prop: string, text: string): boolean {
  const inTitle = isTitle(part, prop)
  if (inTitle ? holdsFigure(text) : proseHoldsFigure(text)) return true
  const phrase = text.trim()
  if (TIMEFRAME.test(phrase)) return false
  return NUMBER_ONLY.test(phrase) && !(TITLES.has(prop) && YEAR_ONLY.test(phrase))
}

/** Whether a setting draws a figure: an option's label, or a format's text beside every number. */
function drawsSetting(reader: Reader, prop: string, value: unknown, loops: Loops): boolean {
  if (AFFIXES.some((affix) => reader.shown(value, loops, true, [affix]).some(isFormatted))) {
    return true
  }
  if (!OPTION_LISTS.has(prop)) return false
  return reader
    .shown(value, loops, false, [OPTION])
    .some((option) => proseHoldsFigure(String(option.value)))
}

function isFormatted({ value }: Shown): boolean {
  return typeof value === 'number' || isFigureText(value)
}

/** Whether a prop is one value, not text joined from pieces. */
function isAlone(part: Part, prop: string): boolean {
  const value = part.props[prop]
  return !Array.isArray(value) && !(isExpr(value) && (value.k === 'BinOp' || value.k === 'Arr'))
}

/** What each parameter of each component holds. */
type Components = ReadonlyMap<string, ReadonlyMap<string, ParameterHolds | undefined>>

export interface ViewProgram {
  root: ElementNode | null
  /** A root that is an expression, `$tab == "a" ? one : two`. */
  rootExpression?: unknown
  components: Components
}

/** Reads a view's programs with the library that draws them. */
export function programReader(library: Library): (markup: string) => ViewProgram {
  const schema = library.toJSONSchema()
  const parser = createParser(schema, library.root)
  const components: Components = new Map(
    Object.entries(componentParameters(library)).map(([name, parameters]) => [
      name,
      new Map(parameters.map((parameter) => [parameter.name, parameter.holds])),
    ])
  )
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
      reader.enter(part)
      const parameters = program.components.get(part.name)
      for (const [prop, value] of Object.entries(part.props)) {
        const holds = parameters?.get(prop)
        if (reader.shown(value, part.loops).some((shown) => isWritten(part, prop, holds, shown))) {
          return true
        }
        if (holds === 'options' && drawsSetting(reader, prop, value, part.loops)) return true
        if (
          holds === 'text' &&
          reader.phrases(value, part.loops).some((phrase) => isFigurePhrase(part, prop, phrase))
        ) {
          return true
        }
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

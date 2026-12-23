/**
 * The typed label held to what the library really draws, not to our reading of
 * it: the Renderer evaluates each program twice, with two sets of answers. A
 * number it draws both times was not read, so it was typed.
 */

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { type Library, Renderer } from '@openuidev/react-lang'
import { act, render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { dashboardViewLibrary } from '@/components/agent/viz/dashboardView'
import { agentViewLibrary } from '@/components/agent/viz/viewComponents'
import { VIEW_EXAMPLES } from './openuiViews'
import { isDashboardProgram, programReader, writesFigures } from './writtenFigures'

interface Cases {
  programs: { name: string; markup: string; typed: boolean }[]
  /** `typed`: the typed numbers the library draws. */
  loops: { name: string; markup: string; typed: number[] }[]
}

const cases = JSON.parse(
  readFileSync(
    resolve(__dirname, '../../../../test/fixtures/agent_views/typed_figures.json'),
    'utf8'
  )
) as Cases

type Answers = Record<string, unknown>

/** What every read of a program answers: other numbers and other counts of rows each time. */
function answers(time: 0 | 1): Answers {
  let next = [900_001, 950_003][time]
  const number = () => {
    next += [2, 6][time]
    return next
  }
  const rows = <Row,>(row: () => Row) => Array.from({ length: 2 + time }, row)
  const priced = () => ({
    symbol: 'SBIN',
    exchange: 'NSE',
    ltp: number(),
    pnl: number(),
    strike: number(),
    legs: rows(() => ({ ltp: number(), pnl: number() })),
  })
  return {
    quotes: { quote: { ltp: number(), high: number(), low: number(), volume: number() } },
    multi_quotes: { results: rows(priced) },
    positions: { positions: rows(priced) },
    option_chain: { chain: rows(priced) },
  }
}

/** Parameters that lay a part out or limit it, whose number is on no screen. */
const NOT_DRAWN: Readonly<Record<string, readonly string[]>> = {
  Box: ['gap', 'padding', 'radius', 'width', 'height', 'flex'],
  Carousel: ['itemWidth', 'gap'],
  Chart: ['height'],
  Circle: ['cx', 'cy', 'r'],
  GeoMap: ['limit'],
  Grid: ['columns', 'minChildWidth', 'gap'],
  Heatmap: ['midpoint'],
  Input: ['rules'],
  Leaderboard: ['limit'],
  Line: ['x1', 'y1', 'x2', 'y2'],
  Path: ['d'],
  Payoff: ['legs'],
  Rect: ['x', 'y', 'width', 'rx'],
  Row: ['height', 'gap'],
  Slider: ['min', 'max', 'step'],
  Svg: ['viewBox', 'width', 'height'],
  SvgText: ['x', 'y', 'size'],
  Table: ['pageSize'],
  Timer: ['seconds'],
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** Every number and text an evaluated value draws, inside a drawing `frame` high. */
function* drawnIn(
  value: unknown,
  state: Record<string, unknown>,
  frame = Number.NaN
): Generator<number | string> {
  if (typeof value === 'number' || typeof value === 'string') yield value
  if (Array.isArray(value)) for (const item of value) yield* drawnIn(item, state, frame)
  if (!isObject(value) || Array.isArray(value)) return
  if (value.__reactive === 'assign') return yield* drawnIn(state[String(value.target)], state)
  if (value.type === 'element' && isObject(value.props)) {
    const { typeName } = value
    const props = value.props
    const isBackground = typeName === 'Rect' && props.height === frame
    const skipped = isBackground ? [...NOT_DRAWN.Rect, 'height'] : NOT_DRAWN[String(typeName)]
    const inside = typeName === 'Svg' ? Number(String(props.viewBox).split(' ')[3]) : frame
    for (const [name, prop] of Object.entries(props)) {
      if (!skipped?.includes(name)) yield* drawnIn(prop, state, inside)
    }
    return
  }
  if ('label' in value && 'value' in value) return yield* drawnIn(value.label, state)
  if ('type' in value) return yield* drawnIn([value.prefix, value.suffix], state)
  for (const field of Object.values(value)) yield* drawnIn(field, state)
}

function numbersIn(drawn: number | string): number[] {
  if (typeof drawn === 'number') return [drawn]
  return [...drawn.replaceAll(',', '').matchAll(/\d+(?:\.\d+)?/g)].map(([digits]) => +digits)
}

/** The values a program's `$variables` start with. */
function startingState(markup: string): Record<string, unknown> {
  const raw = [...markup.matchAll(/^(\$\w+)\s*=\s*(.+)$/gm)]
  const state: Record<string, unknown> = {}
  for (const [, name, text] of raw) if (!text.startsWith('$')) state[name] = JSON.parse(text)
  for (const [, name, text] of raw) if (text.startsWith('$')) state[name] = state[text]
  return state
}

const libraryOf = (markup: string) =>
  isDashboardProgram(markup) ? dashboardViewLibrary : agentViewLibrary

/** The parts of the program drawn last, as the Renderer evaluated them. */
let evaluated: unknown

/**
 * The library with a root that keeps its parts instead of drawing them. Every
 * Renderer asks for the schema, which is worked out once here.
 */
function recorder(library: Library): Library {
  const root = String(library.root)
  const component = ({ props }: { props: unknown }) => {
    evaluated = props
    return null
  }
  const components = { ...library.components, [root]: { ...library.components[root], component } }
  const schema = library.toJSONSchema()
  return { ...library, components, toJSONSchema: () => schema } as Library
}

const recorders = new Map(
  [agentViewLibrary, dashboardViewLibrary].map((library) => [library, recorder(library)])
)

/** What the Renderer draws of a program with these answers. */
async function drawnValues(markup: string, read: Answers): Promise<(number | string)[]> {
  const library = recorders.get(libraryOf(markup))
  if (!library) throw new Error('no library')
  evaluated = undefined
  const tools = Object.fromEntries(
    Object.entries(read).map(([name, answer]) => [name, async () => answer])
  )
  const view = render(
    <Renderer
      library={library}
      response={markup}
      isStreaming={false}
      toolProvider={tools}
      onError={() => {}}
    />
  )
  await act(async () => {})
  view.unmount()
  return [...drawnIn(evaluated, startingState(markup))]
}

const TIMES = [answers(0), answers(1)]

/** The drawn values of a program that stay the same whatever its reads answer. */
async function unreadValues(markup: string): Promise<(number | string)[]> {
  const first = await drawnValues(markup, TIMES[0])
  const second = new Set(await drawnValues(markup, TIMES[1]))
  return first.filter((value) => second.has(value))
}

/** The typed numbers a program draws. A sum or a share of nothing is 0. */
async function typedNumbers(markup: string): Promise<number[]> {
  const numbers = (await unreadValues(markup)).flatMap(numbersIn)
  return [...new Set(numbers)].filter((number) => number !== 0)
}

const readers = new Map(
  [agentViewLibrary, dashboardViewLibrary].map((library) => [library, programReader(library)])
)

function labelled(markup: string): boolean {
  const read = readers.get(libraryOf(markup))
  if (!read) throw new Error('no reader')
  return writesFigures(read(markup), startingState(markup))
}

/** mulberry32: the same programs on every run. */
function seeded(seed: number): () => number {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state)
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296
  }
}

/** Random programs that read, loop, name, choose and format numbers in every way a view does. */
class Program {
  private readonly random: () => number
  private readonly share: number
  private readonly lines: string[] = []
  private names = 0
  private literal = 5003

  /** @param share - How many of its numbers it types; at 0 every number is read. */
  constructor(seed: number, share: number) {
    this.random = seeded(seed)
    this.share = share
  }

  private pick<Item>(items: readonly Item[]): Item {
    return items[Math.floor(this.random() * items.length)]
  }

  private chance(share: number): boolean {
    return this.random() < share
  }

  private typed(): string {
    this.literal += 7
    return String(this.literal)
  }

  /** A statement of its own, so its loops and names are not those around it. */
  private named(text: string): string {
    this.names += 1
    const name = `n${this.names}`
    this.lines.push(`${name} = ${text}`)
    return name
  }

  /** Rows of `{ltp, pnl, legs: [{ltp, pnl}]}`, read or written. */
  private rows(loops: readonly string[], depth: number, inside = false): string {
    if (loops.length > 0 && this.chance(0.5)) return `${this.pick(loops)}.legs`
    if (depth > 0 && this.chance(0.2)) {
      return `@Filter(${this.rows(loops, depth - 1)}, "ltp", "!=", -1)`
    }
    if (depth > 0 && this.chance(0.15)) return this.named(this.rows([], depth - 1))
    if (this.chance(this.share > 0 ? 0.45 : 1)) return this.pick(['m.results', 'p.positions'])
    const row = () => {
      const legs = inside ? '' : `, legs: ${this.rows([], 0, true)}`
      return `{ltp: ${this.leaf()}, pnl: ${this.leaf()}${legs}}`
    }
    return `[${row()}, ${row()}]`
  }

  private leaf(): string {
    if (this.chance(this.share)) return this.typed()
    return `q.quote.${this.pick(['ltp', 'high', 'low', 'volume'])}`
  }

  private field(): string {
    return this.pick(['ltp', 'pnl'])
  }

  /** One number. */
  private number(loops: readonly string[], depth: number): string {
    const less = () => this.number(loops, depth - 1)
    if (loops.length > 0 && this.chance(0.5)) return `${this.pick(loops)}.${this.field()}`
    if (depth <= 0) return this.leaf()
    return this.pick([
      () => this.leaf(),
      () => this.named(this.number([], depth - 1)),
      () => `($t == "a" ? ${less()} : ${less()})`,
      () => `(${less()} > 0 && ${less()})`,
      () => `(${less()} || ${less()})`,
      () => `@Round(${less()}, 2)`,
      () => `(${less()} / 100)`,
      () => (this.chance(this.share) ? `(${this.pick(['100', '2'])} % ${less()})` : less()),
      () => `(${less()} ${this.pick(['+', '-'])} ${less()})`,
      () => `(${less()} * ${this.chance(this.share) ? this.typed() : '100'})`,
      () => `@${this.pick(['Max', 'Sum', 'First', 'Last'])}(${this.numbers(loops, depth - 1)})`,
      () => `${this.rows(loops, depth - 1)}[0].${this.field()}`,
      () => `@First(${this.rows(loops, depth - 1)}).${this.field()}`,
    ])()
  }

  /** A list of numbers. */
  private numbers(loops: readonly string[], depth: number): string {
    if (this.chance(0.4)) return `${this.rows(loops, depth)}.${this.field()}`
    if (this.chance(0.3)) return `[${this.number(loops, depth)}, ${this.number(loops, depth)}]`
    return this.loop(loops, depth, (inner) => this.number(inner, depth))
  }

  /** An `@Each`, whose variable is often the one of a loop around it, or the name of a statement. */
  private loop(
    loops: readonly string[],
    depth: number,
    drawn: (loops: readonly string[]) => string
  ): string {
    const reused = loops.length > 0 && this.chance(0.5)
    const variable = this.pick(reused ? loops : ['r', 's', 't', 'q'])
    const inner = [...loops, variable]
    const each = `@Each(${this.rows(loops, depth)}, "${variable}", ${drawn(inner)})`
    return loops.length === 0 && this.chance(0.3) ? this.named(each) : each
  }

  private many(draw: (loops: readonly string[]) => string): string {
    if (this.chance(0.2)) return `[${draw([])}]`
    if (this.chance(0.3)) return this.loop([], 1, draw)
    return this.loop([], 1, (loops) => this.loop(loops, 1, draw))
  }

  private text(loops: readonly string[]): string {
    const number = this.number(loops, 2)
    return this.pick([
      number,
      `"At " + ${number}`,
      `@Format(${number})`,
      `@Format(${number}, "currency", 2)`,
    ])
  }

  private label(): string {
    return this.chance(this.share) ? `"${this.typed()}"` : '"Now"'
  }

  private picker(): string {
    return this.pick([
      `SegmentedControl($t, [{value: "a", label: ${this.label()}}, "b"])`,
      `Select($t, ["a", ${this.label()}])`,
      `Slider($n, 100, 9000, 50, "Rows")`,
    ])
  }

  private col(): string {
    const part = () =>
      this.pick([
        () => `Title(${this.text([])})`,
        () => this.picker(),
        () => `Sparkline(${this.numbers([], 2)})`,
        () => `Chart("bar", ${this.rows([], 1)}, "symbol", ["ltp"])`,
        () => `Table(["Now", "Then"], ${this.many((loops) => `["a", ${this.number(loops, 2)}]`)})`,
        () => `Col(${this.many((loops) => `Text(["At ", ${this.text(loops)}])`)})`,
        () => `List(${this.many((loops) => `ListItem("Now", ${this.text(loops)})`)})`,
        () => `Grid([Text(${this.text([])}), Timer(300, "Next")], 2, 240, 4)`,
        () =>
          `Svg([Path("M3 3 L 240 3 cr"), Line(0, 100, 320, 100), Rect(0, 0, 320, ${this.leaf()})], "0 0 320 120", "Shape", 320, 120)`,
      ])()
    return `Col([${this.named(part())}, ${this.named(part())}])`
  }

  private format(): string {
    if (!this.chance(this.share)) return '"number"'
    const affix = this.pick([`suffix: " (up ${this.typed()})"`, `prefix: "${this.typed()},"`])
    return `{type: "number", ${affix}}`
  }

  private dashboard(): string {
    const part = () =>
      this.pick([
        () =>
          `Kpis(${this.many((loops) => `Kpi("Now", ${this.number(loops, 2)}, ${this.format()})`)})`,
        () => `KeyValues(${this.many((loops) => `KeyValue("Now", ${this.number(loops, 2)})`)})`,
        () => `Row([Card("Now", [Table([Column("Now", ${this.numbers([], 2)})])])])`,
        () => `Row([Card("Now", [Bars(["a"], [Series("Now", ${this.numbers([], 2)})])])])`,
        () =>
          `Row([Card("Now", [Bars(["a"], ${this.many((loops) => `Series("Now", [${this.number(loops, 2)}])`)})])])`,
      ])()
    const filters = `FilterBar([SelectFilter($t, [{value: "a", label: ${this.label()}}], "Which")])`
    return `Dashboard([${filters}, Section("", [${this.named(part())}, ${this.named(part())}])])`
  }

  write(root: 'Col' | 'Dashboard'): string {
    const entry = root === 'Col' ? this.col() : this.dashboard()
    return [
      `root = ${entry}`,
      ...this.lines,
      `s = ${this.rows([], 0)}`,
      '$t = "a"',
      `$n = ${this.chance(this.share) ? this.typed() : 0}`,
      'q = Query("quotes", {symbol: "SBIN", exchange: "NSE"}, {})',
      'm = Query("multi_quotes", {symbols: [{symbol: "SBIN", exchange: "NSE"}]}, {results: []})',
      'p = Query("positions", {}, {positions: []})',
    ].join('\n')
  }
}

const ROOTS = ['Col', 'Dashboard'] as const
const BATCH = 50
/** The seeds below `count` for each root, one test for each batch of them. */
const batches = (count: number) =>
  ROOTS.flatMap((root) =>
    Array.from({ length: count / BATCH }, (_, at) => ({ root, first: at * BATCH }))
  )
const seedsFrom = (first: number) => Array.from({ length: BATCH }, (_, at) => first + at)
/** From programs that type one number among many reads to programs that type half of them. */
const SHARES = [0.08, 0.25, 0.5]

describe('the shared cases, drawn', () => {
  it.each(cases.loops)('loops: $name', async ({ markup, typed }) => {
    expect((await typedNumbers(markup)).sort((a, b) => a - b)).toEqual(typed)
    expect(labelled(markup)).toBe(typed.length > 0)
  })

  it.each(cases.programs.filter(({ typed }) => !typed))('$name: every number is read', async ({
    markup,
  }) => {
    const unread = await unreadValues(markup)
    expect(unread.filter((value) => typeof value === 'number' && value >= 100)).toEqual([])
  })
})

describe("the guide's own views", () => {
  it('are labelled only where their numbers come from a page', () => {
    const views = VIEW_EXAMPLES.map((example) => example.slice(example.indexOf('root = ')))
    expect(views.filter(labelled)).toEqual(views.filter((view) => view.includes('WebSources(')))
  })
})

describe('what the Renderer draws', () => {
  it.each(
    batches(400)
  )('is labelled wherever a random $root draws a typed number, seeds from $first', async ({
    root,
    first,
  }) => {
    const missed: string[] = []
    let drawing = 0
    for (const seed of seedsFrom(first)) {
      const markup = new Program(seed, SHARES[seed % SHARES.length]).write(root)
      const typed = await typedNumbers(markup)
      if (typed.length === 0) continue
      drawing += 1
      if (!labelled(markup)) missed.push(`seed ${seed} draws ${typed}\n${markup}`)
    }
    expect(missed).toEqual([])
    expect(drawing).toBeGreaterThan(BATCH / 4)
  })

  it.each(
    batches(100)
  )('is not labelled when a random $root only reads its numbers, seeds from $first', async ({
    root,
    first,
  }) => {
    for (const seed of seedsFrom(first)) {
      const markup = new Program(seed, 0).write(root)
      expect(await typedNumbers(markup), markup).toEqual([])
      expect(labelled(markup), markup).toBe(false)
    }
  })
})

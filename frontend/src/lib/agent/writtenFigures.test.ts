/**
 * The cases the server's refusal is held to, read by the browser's label:
 * every figure a view writes is found, whatever the server refused, and a view
 * that only reads is not called typed.
 */

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { dashboardViewLibrary } from '@/components/agent/viz/dashboardView'
import { agentViewLibrary } from '@/components/agent/viz/viewComponents'
import {
  figureInProse,
  figureInTitle,
  isDashboardProgram,
  isFigureText,
  programReader,
  writesFigures,
} from './writtenFigures'

interface Cases {
  labels: { refused: string[]; drawn: string[] }
  programs: { name: string; markup: string; refused: boolean; typed: boolean }[]
  roots: { name: string; markup: string; root: string }[]
  texts: Record<
    | 'figure'
    | 'notFigure'
    | 'figureInProse'
    | 'notFigureInProse'
    | 'figureInTitle'
    | 'notFigureInTitle',
    string[]
  >
}

const cases = JSON.parse(
  readFileSync(
    resolve(__dirname, '../../../../test/fixtures/agent_views/typed_figures.json'),
    'utf8'
  )
) as Cases

const readCol = programReader(agentViewLibrary)
const readDashboard = programReader(dashboardViewLibrary)

/** The values a program's `$variables` start with, as the renderer's store holds them. */
function startingState(markup: string): Record<string, unknown> {
  const state: Record<string, unknown> = {}
  const raw = [...markup.matchAll(/^(\$\w+)\s*=\s*(.+)$/gm)]
  for (const [, name, text] of raw) {
    if (!text.startsWith('$')) state[name] = JSON.parse(text)
  }
  for (const [, name, text] of raw) if (text.startsWith('$')) state[name] = state[text]
  return state
}

function typed(markup: string, state = startingState(markup)): boolean {
  const read = isDashboardProgram(markup) ? readDashboard : readCol
  return writesFigures(read(markup), state)
}

function kpi(label: string): string {
  return `root = Dashboard([s])\ns = Section("", [Kpis([Kpi(${JSON.stringify(label)}, 24500)])])`
}

describe('the cases the server and the browser share', () => {
  it.each(cases.programs)('$name', ({ markup, typed: expected }) => {
    expect(typed(markup)).toBe(expected)
  })

  it.each([
    ...cases.labels.refused,
    ...cases.labels.drawn,
  ])('finds a written figure whatever its label: %s', (label) => {
    expect(typed(kpi(label))).toBe(true)
  })

  it.each(cases.roots)('draws $name with $root', ({ markup, root }) => {
    expect(isDashboardProgram(markup)).toBe(root === 'Dashboard')
  })

  it.each(cases.texts.figure)('reads %s as a figure', (text) => {
    expect(isFigureText(text)).toBe(true)
  })

  it.each(cases.texts.notFigure)('does not read %j as a figure', (text) => {
    expect(isFigureText(text)).toBe(false)
  })

  it.each(cases.texts.figureInProse)('finds the figure in %s', (text) => {
    expect(figureInProse(text)).toBe(true)
  })

  it.each(cases.texts.notFigureInProse)('finds no figure in %s', (text) => {
    expect(figureInProse(text)).toBe(false)
  })

  it.each(cases.texts.figureInTitle)('finds the figure in the title %s', (text) => {
    expect(figureInTitle(text)).toBe(true)
  })

  it.each(cases.texts.notFigureInTitle)('finds no figure in the title %s', (text) => {
    expect(figureInTitle(text)).toBe(false)
  })
})

describe('what a view writes', () => {
  const Q = 'q = Query("positions", {}, {positions: []})'

  it.each([
    [
      'a loop over written rows',
      'root = Col([t])\nt = Table(["A"], @Each([{v: 5}], "r", [r.v]))',
      true,
    ],
    [
      'a loop over read rows',
      `root = Col([t])\nt = Table(["A"], @Each(q.positions, "r", [r.pnl]))\n${Q}`,
      false,
    ],
    [
      'a badge in a loop',
      `root = Col([t])\nt = Table(["A"], @Each(q.positions, "r", [Badge("+1.2%")]))\n${Q}`,
      true,
    ],
    [
      'a field of written rows',
      'root = Col([s])\ns = Sparkline(rows.v)\nrows = [{v: 1}, {v: 2}]',
      true,
    ],
    ['a lone short number', 'root = Col([Title("45")])', true],
    ['a payment worked out', 'root = Col([Title(@Format(@Payment(100, 0.01, 12)))])', true],
    ['a part of a read total', `root = Col([Title(@Format(@Percent(q.pnl, 100)))])\n${Q}`, false],
    [
      'a choice between two parts',
      'root = Col([$t == "a" ? Text("x") : Text("LTP 24,500")])\n$t = "a"',
      true,
    ],
    ['a colour', 'root = Col([Text("ok", "sm", "#024500")])', false],
    ['a contract', 'root = Col([Text("NIFTY30DEC2624000CE")])', false],
  ])('%s', (_name, markup, expected) => {
    expect(typed(markup)).toBe(expected)
  })

  it("uses a $variable's current value, not the one it started with", () => {
    const markup = 'root = Col([Input($n, "Quantity"), Title("Ordering " + $n)])\n$n = ""'

    expect(typed(markup, { $n: '' })).toBe(false)
    expect(typed(markup, { $n: '2500' })).toBe(true)
  })

  it('labels a program too large to read whole', () => {
    const steps = Array.from({ length: 17 }, (_, at) => `n${at} = [n${at + 1}, n${at + 1}]`)
    const markup = ['root = Col([Table(["A"], n0)])', ...steps, 'n17 = "x"'].join('\n')

    expect(typed(markup)).toBe(true)
  })

  it('reads texts nested in each other once', () => {
    let part = 'Text(q.name)'
    for (let depth = 0; depth < 14; depth += 1) part = `(q.name ? Text([${part}, "x"]) : "y")`

    expect(typed(`root = Col([${part}])\n${Q}`)).toBe(false)
  })
})

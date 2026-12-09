import { expect, test } from 'vitest'
import {
  computePayoff,
  daysToExpiry,
  payoffPriceRange,
  probabilityOfProfit,
  type StrategyLeg,
} from '@/lib/strategyMath'
import { STRATEGY_TEMPLATES } from '@/lib/strategyTemplates'
import { mathData, recorder } from './measure'

interface TableLeg {
  side: 'BUY' | 'SELL'
  optionType: 'CE' | 'PE'
  strikeOffset: number
  strike: number
  lots: number
  premium: number
}

interface TableTemplate {
  id: string
  legs: TableLeg[]
  expected: {
    breakevens: number[]
    maxProfit: number | 'inf' | '-inf'
    maxLoss: number | 'inf' | '-inf'
    probabilityOfProfit: number
  }
}

interface TemplateTable {
  spot: number
  lotSize: number
  expiry: string
  valuedAt: string
  days: number
  ivPct: number
  multiExpiry: string[]
  templates: TableTemplate[]
}

const table = mathData<TemplateTable>('strategy_templates')
const EXPIRY = table.expiry
const NOW = new Date(table.valuedAt)
const STEPS = 240

function strategyLegs(template: TableTemplate): StrategyLeg[] {
  return template.legs.map((leg, index) => ({
    id: `${template.id}-${index}`,
    segment: 'OPTION',
    side: leg.side,
    lots: leg.lots,
    lotSize: table.lotSize,
    expiry: EXPIRY,
    strike: leg.strike,
    optionType: leg.optionType,
    price: leg.premium,
    iv: table.ivPct,
    active: true,
    symbol: `NIFTY${EXPIRY}${leg.strike}${leg.optionType}`,
  }))
}

function recordBound(
  record: ReturnType<typeof recorder>,
  name: string,
  found: number,
  expected: number | 'inf' | '-inf'
): void {
  if (typeof expected === 'number') {
    record(name, found, expected, 'rupees')
  } else {
    record(`${name}_unbounded`, Number.isFinite(found) ? 0 : 1, 1)
  }
}

test('frontend-templates-match-table', () => {
  const byId = new Map(table.templates.map((template) => [template.id, template]))
  for (const template of STRATEGY_TEMPLATES) {
    if (table.multiExpiry.includes(template.id)) continue
    const row = byId.get(template.id)
    expect.soft(row, `${template.id} is not in the reference table`).toBeDefined()
    if (!row) continue
    const shape = (
      legs: { side: string; optionType: string; strikeOffset: number; lots: number }[]
    ) =>
      legs.map(({ side, optionType, strikeOffset, lots }) => ({
        side,
        optionType,
        strikeOffset,
        lots,
      }))
    expect.soft(shape(template.legs), `${template.id} legs`).toEqual(shape(row.legs))
  }
  const listed = new Set(STRATEGY_TEMPLATES.map((template) => template.id))
  for (const row of table.templates) {
    expect.soft(listed.has(row.id), `${row.id} is no longer a template`).toBe(true)
  }
})

for (const template of table.templates) {
  test(`frontend-template-${template.id}`, ({ task }) => {
    const record = recorder(task.meta)
    const legs = strategyLegs(template)
    const days = daysToExpiry(EXPIRY, NOW)
    const years = days / 365
    const range = payoffPriceRange(table.spot, legs, table.ivPct, years)
    const result = computePayoff(legs, table.spot, days, 0, range, STEPS, 0, table.ivPct, NOW)
    record('breakevens', result.breakevens.length, template.expected.breakevens.length)
    template.expected.breakevens.forEach((expected, index) => {
      record(`breakeven_${index}`, result.breakevens[index] ?? Number.NaN, expected)
    })
    recordBound(record, 'max_profit', result.maxProfit, template.expected.maxProfit)
    recordBound(record, 'max_loss', result.maxLoss, template.expected.maxLoss)
    const pop = probabilityOfProfit(result.samples, table.spot, table.ivPct, years)
    expect.soft(pop, 'no probability of profit').not.toBeNull()
    if (pop !== null) record('probability_of_profit', pop, template.expected.probabilityOfProfit)
  })
}

interface DatedLeg {
  root: string
  series: string
  expiry: string
  at: string
  days: number
}

test('frontend-expiry-close-dated', ({ task }) => {
  const record = recorder(task.meta)
  for (const leg of mathData<{ legs: DatedLeg[] }>('expiry_close').legs) {
    const name = `days_${leg.series}_${leg.root}_${leg.expiry}_${leg.at.slice(5, 16).replace(/[-:T]/g, '')}`
    record(name, daysToExpiry(leg.expiry, new Date(leg.at)), leg.days, 'days')
  }
})

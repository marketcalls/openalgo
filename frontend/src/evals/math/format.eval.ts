import { expect, type TaskMeta, test } from 'vitest'
import {
  compactIndian,
  formatIndian,
  formatPercent,
  formatStrike,
  snapTick,
} from '@/lib/trading/format'
import { mathData, recorder } from './measure'

interface FormatRow {
  function: 'formatIndian' | 'formatPercent' | 'formatStrike' | 'compactIndian'
  args: number[]
  expected: string
}

interface TickRow {
  price: number
  tick: number
  nearest: number[]
}

const formatters: Record<FormatRow['function'], (args: number[]) => string> = {
  formatIndian: ([value, decimals]) => formatIndian(value, decimals),
  formatPercent: ([value, decimals]) => formatPercent(value, decimals),
  formatStrike: ([value]) => formatStrike(value),
  compactIndian: ([value]) => compactIndian(value),
}

test('frontend-indian-format', ({ task }) => {
  const rows = mathData<{ rows: FormatRow[] }>('formatting').rows
  let mismatches = 0
  for (const row of rows) {
    const found = formatters[row.function](row.args)
    if (found !== row.expected) mismatches += 1
    expect.soft(found, `${row.function}(${row.args.join(', ')})`).toBe(row.expected)
  }
  recorder(task.meta)('mismatches', mismatches, 0, 'strings')
})

const tickRows = mathData<{ tick_rounding: TickRow[] }>('orders').tick_rounding

function snapCase(rows: TickRow[]) {
  return ({ task }: { task: { meta: TaskMeta } }) => {
    const record = recorder(task.meta)
    for (const row of rows) {
      const found = snapTick(row.price, row.tick, row.price)
      const closest = row.nearest.reduce((best, value) =>
        Math.abs(value - found) < Math.abs(best - found) ? value : best
      )
      record(`${row.price}@${row.tick}`, found, closest)
    }
  }
}

test('frontend-tick-snap-paise', snapCase(tickRows.filter((row) => row.tick >= 0.01)))
test('frontend-tick-snap-below-paise', snapCase(tickRows.filter((row) => row.tick < 0.01)))

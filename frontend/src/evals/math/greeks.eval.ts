import { expect, test } from 'vitest'
import { legGreeks, normCdf } from '@/lib/optionGreeks'
import { normCdf as strategyNormCdf } from '@/lib/strategyMath'
import { mathData, recorder } from './measure'

interface Black76Vector {
  id: string
  flag: 'c' | 'p'
  forward: number
  strike: number
  minutes: number
  rate_pct: number
  sigma: number
  expected: { price: number; delta: number; gamma: number; theta: number; vega: number }
}

interface ParityPoint {
  id: string
  forward: number
  strike: number
  minutes: number
  rate_pct: number
  sigma: number
  call: number
  put: number
  discount: number
}

const black76 = mathData<{ minutes_per_year: number; vectors: Black76Vector[] }>('black76')
const parity = mathData<{ minutes_per_year: number; points: ParityPoint[] }>('parity')
const cdfPoints = mathData<{ points: { x: number; cdf: number }[] }>('norm_cdf').points
const MIN_TIME_VALUE = 0.01

function worstError(cdf: (x: number) => number): number {
  return Math.max(...cdfPoints.map((point) => Math.abs(cdf(point.x) - point.cdf)))
}

test('frontend-norm-cdf', ({ task }) => {
  recorder(task.meta)('max_error', worstError(normCdf), 0)
})

test('frontend-strategy-norm-cdf', ({ task }) => {
  recorder(task.meta)('max_error', worstError(strategyNormCdf), 0)
})

for (const vector of black76.vectors) {
  test(`frontend-black76-${vector.id}`, ({ task }) => {
    const record = recorder(task.meta)
    const years = vector.minutes / black76.minutes_per_year
    const greeks = legGreeks(
      vector.flag,
      vector.forward,
      vector.strike,
      years,
      vector.rate_pct,
      vector.expected.price
    )
    expect(greeks, 'no Greeks for a priced leg').not.toBeNull()
    expect(greeks?.iv, 'no IV for a priced leg').not.toBeNull()
    if (!greeks || greeks.iv === null) return
    record('iv', greeks.iv, vector.sigma * 100, '%')
    record('delta', greeks.delta, vector.expected.delta)
    record('gamma', greeks.gamma, vector.expected.gamma)
    record('theta', greeks.theta, vector.expected.theta)
    record('vega', greeks.vega, vector.expected.vega)
  })
}

function hasTimeValue(point: ParityPoint): boolean {
  const callTime = point.call - Math.max(point.forward - point.strike, 0)
  const putTime = point.put - Math.max(point.strike - point.forward, 0)
  return Math.min(callTime, putTime) >= MIN_TIME_VALUE
}

function pair(point: ParityPoint) {
  const years = point.minutes / parity.minutes_per_year
  return {
    call: legGreeks('c', point.forward, point.strike, years, point.rate_pct, point.call),
    put: legGreeks('p', point.forward, point.strike, years, point.rate_pct, point.put),
  }
}

test('frontend-put-call-parity', ({ task }) => {
  const record = recorder(task.meta)
  let ivGap = 0
  let deltaGap = 0
  for (const point of parity.points.filter(hasTimeValue)) {
    const { call, put } = pair(point)
    expect.soft(call && put, `${point.id}: no Greeks for a priced pair`).toBeTruthy()
    expect
      .soft(call?.iv != null && put?.iv != null, `${point.id}: no IV for a priced pair`)
      .toBe(true)
    if (!call || !put || call.iv === null || put.iv === null) continue
    ivGap = Math.max(ivGap, Math.abs(call.iv - put.iv))
    deltaGap = Math.max(deltaGap, Math.abs(call.delta - put.delta - point.discount))
  }
  record('iv_gap_max', ivGap, 0, '%')
  record('delta_gap_max', deltaGap, 0)
})

test('frontend-iv-round-trip', ({ task }) => {
  let worst = 0
  for (const point of parity.points.filter(hasTimeValue)) {
    const { call } = pair(point)
    expect.soft(call?.iv ?? null, `${point.id}: no IV for a priced call`).not.toBeNull()
    if (call && call.iv !== null) worst = Math.max(worst, Math.abs(call.iv - point.sigma * 100))
  }
  recorder(task.meta)('iv_error_max', worst, 0, '%')
})

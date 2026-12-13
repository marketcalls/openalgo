import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import type { ForwardSource } from '@/types/option-chain'
import {
  black76Greeks,
  black76Price,
  chainGreeks,
  forwardFromParity,
  impliedVolatility,
  legGreeks,
  normCdf,
  priceForGreeks,
  yearsToExpiry,
} from './optionGreeks'

/**
 * Reference values generated from the `opengreeks` Rust library (Black-76), the
 * same implementation `services/option_greeks_service.py` calls. These pin the
 * browser-side math to the server's so the option chain and
 * `/api/v1/optiongreeks` cannot silently drift apart.
 *
 * Regenerate with opengreeks.black76.{black,implied_volatility,delta,gamma,theta,vega}.
 */
const GOLDEN = [
  {
    label: 'atm 7d c',
    flag: 'c' as const,
    F: 24000.0,
    K: 24000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 192.2580800966898,
    iv: 0.14499999999999694,
    delta: 0.5040053766686811,
    gamma: 0.0008277636376495706,
    theta: -13.732258571768984,
    vega: 13.258732414121775,
  },
  {
    label: 'atm 7d p',
    flag: 'p' as const,
    F: 24000.0,
    K: 24000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 192.2580800966898,
    iv: 0.14499999999999694,
    delta: -0.49599462333131894,
    gamma: 0.0008277636376495706,
    theta: -13.732258571768984,
    vega: 13.258732414121775,
  },
  {
    label: 'otm 7d c',
    flag: 'c' as const,
    F: 24000.0,
    K: 25000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 16.779852479276315,
    iv: 0.18999999999998973,
    delta: 0.06198827359123628,
    gamma: 0.00019350672320791714,
    theta: -5.5119197256111585,
    vega: 4.061414534660854,
  },
  {
    label: 'otm 7d p',
    flag: 'p' as const,
    F: 24000.0,
    K: 25000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 1016.7798524792779,
    iv: 0.1900000000000082,
    delta: -0.9380117264087637,
    gamma: 0.00019350672320791714,
    theta: -5.5119197256111585,
    vega: 4.061414534660854,
  },
  {
    label: 'itm 7d c',
    flag: 'c' as const,
    F: 24000.0,
    K: 23000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 1021.7517103513492,
    iv: 0.21000000000000466,
    delta: 0.930293954588756,
    gamma: 0.00019174878027418657,
    theta: -6.672227146592847,
    vega: 4.448151431061897,
  },
  {
    label: 'itm 7d p',
    flag: 'p' as const,
    F: 24000.0,
    K: 23000.0,
    t: 0.019178082191780823,
    r: 0.0,
    price: 21.75171035135031,
    iv: 0.21000000000001373,
    delta: -0.069706045411244,
    gamma: 0.00019174878027418657,
    theta: -6.672227146592847,
    vega: 4.448151431061897,
  },
  {
    label: 'deep otm 2d c',
    flag: 'c' as const,
    F: 24000.0,
    K: 26000.0,
    t: 0.005479452054794521,
    r: 0.0,
    price: 0.17965380649746265,
    iv: 0.3500000000000394,
    delta: 0.0010471461343988166,
    gamma: 5.648890879193433e-6,
    theta: -0.5460078636108062,
    vega: 0.06240089869837787,
  },
  {
    label: 'deep otm 2d p',
    flag: 'p' as const,
    F: 24000.0,
    K: 26000.0,
    t: 0.005479452054794521,
    r: 0.0,
    price: 2000.1796538064991,
    iv: 0.3500000000091711,
    delta: -0.9989528538656012,
    gamma: 5.648890879193433e-6,
    theta: -0.5460078636108062,
    vega: 0.06240089869837787,
  },
  {
    label: 'near expiry 4h c',
    flag: 'c' as const,
    F: 24000.0,
    K: 24050.0,
    t: 0.00045662100456621003,
    r: 0.0,
    price: 7.255138197684573,
    iv: 0.12000000000000843,
    delta: 0.20887577807036753,
    gamma: 0.004668247184536913,
    theta: -53.04151979099037,
    vega: 1.4733755497497325,
  },
  {
    label: 'near expiry 4h p',
    flag: 'p' as const,
    F: 24000.0,
    K: 24050.0,
    t: 0.00045662100456621003,
    r: 0.0,
    price: 57.25513819768457,
    iv: 0.12000000000019669,
    delta: -0.7911242219296325,
    gamma: 0.004668247184536913,
    theta: -53.04151979099037,
    vega: 1.4733755497497325,
  },
  {
    label: 'long 180d c',
    flag: 'c' as const,
    F: 24000.0,
    K: 24000.0,
    t: 0.4931506849315068,
    r: 0.0,
    price: 873.7831949727006,
    iv: 0.1300000000000002,
    delta: 0.5182038165619313,
    gamma: 0.0001818918381402533,
    theta: -2.425490286565043,
    vega: 67.16742332026274,
  },
  {
    label: 'long 180d p',
    flag: 'p' as const,
    F: 24000.0,
    K: 24000.0,
    t: 0.4931506849315068,
    r: 0.0,
    price: 873.7831949727006,
    iv: 0.1299999999999999,
    delta: -0.48179618343806874,
    gamma: 0.0001818918381402533,
    theta: -2.425490286565043,
    vega: 67.16742332026274,
  },
  {
    label: 'with rate c',
    flag: 'c' as const,
    F: 24000.0,
    K: 24500.0,
    t: 0.0821917808219178,
    r: 0.065,
    price: 224.11827128255712,
    iv: 0.15500000000000022,
    delta: 0.32756521735273736,
    gamma: 0.00033748145600977637,
    theta: -6.357627404902681,
    vega: 24.764666624016026,
  },
  {
    label: 'with rate p',
    flag: 'p' as const,
    F: 24000.0,
    K: 24500.0,
    t: 0.0821917808219178,
    r: 0.065,
    price: 721.4541612008545,
    iv: 0.1549999999999996,
    delta: -0.667106562483852,
    gamma: 0.00033748145600977637,
    theta: -6.269060739574764,
    vega: 24.764666624016026,
  },
  {
    label: 'bank 30d c',
    flag: 'c' as const,
    F: 52000.0,
    K: 52500.0,
    t: 0.0821917808219178,
    r: 0.0,
    price: 523.4310976594134,
    iv: 0.12500000000000977,
    delta: 0.4016364920696951,
    gamma: 0.0002075424269387043,
    theta: -12.011873339945556,
    vega: 57.65699203173867,
  },
  {
    label: 'bank 30d p',
    flag: 'p' as const,
    F: 52000.0,
    K: 52500.0,
    t: 0.0821917808219178,
    r: 0.0,
    price: 1023.4310976594134,
    iv: 0.125000000000001,
    delta: -0.5983635079303049,
    gamma: 0.0002075424269387043,
    theta: -12.011873339945556,
    vega: 57.65699203173867,
  },
  {
    label: 'mcx crude c',
    flag: 'c' as const,
    F: 6200.0,
    K: 6300.0,
    t: 0.0547945205479452,
    r: 0.0,
    price: 118.23788513784848,
    iv: 0.28000000000000175,
    delta: 0.41630783406695304,
    gamma: 0.0009600464456751342,
    theta: -3.963408401569,
    vega: 5.662012002241426,
  },
  {
    label: 'mcx crude p',
    flag: 'p' as const,
    F: 6200.0,
    K: 6300.0,
    t: 0.0547945205479452,
    r: 0.0,
    price: 218.23788513784848,
    iv: 0.2800000000000006,
    delta: -0.583692165933047,
    gamma: 0.0009600464456751342,
    theta: -3.963408401569,
    vega: 5.662012002241426,
  },
  {
    label: 'cds usdinr c',
    flag: 'c' as const,
    F: 88.5,
    K: 89.0,
    t: 0.0410958904109589,
    r: 0.0,
    price: 0.13269791501657124,
    iv: 0.04499999999999876,
    delta: 0.269932970947923,
    gamma: 0.40949980185408447,
    theta: -0.00889697570783575,
    vega: 0.05931317138557167,
  },
  {
    label: 'cds usdinr p',
    flag: 'p' as const,
    F: 88.5,
    K: 89.0,
    t: 0.0410958904109589,
    r: 0.0,
    price: 0.6326979150165641,
    iv: 0.04499999999999567,
    delta: -0.730067029052077,
    gamma: 0.40949980185408447,
    theta: -0.00889697570783575,
    vega: 0.05931317138557167,
  },
]

/** Relative comparison, so gamma at 5e-6 is held to the same standard as vega at 67. */
function expectClose(actual: number, expected: number, rtol: number, label: string) {
  const scale = Math.max(Math.abs(expected), 1e-12)
  const relErr = Math.abs(actual - expected) / scale
  expect(relErr, `${label}: got ${actual}, expected ${expected}`).toBeLessThan(rtol)
}

describe('normCdf', () => {
  it('matches known values to double precision', () => {
    expect(normCdf(0)).toBeCloseTo(0.5, 15)
    expect(normCdf(1)).toBeCloseTo(0.841344746068543, 14)
    expect(normCdf(-1)).toBeCloseTo(0.158655253931457, 14)
    expect(normCdf(1.96)).toBeCloseTo(0.9750021048517795, 14)
    expect(normCdf(-3)).toBeCloseTo(0.0013498980316300933, 14)
    // Hart's rational approximation lands within a few ULP of 1 in the far tail.
    expect(normCdf(8)).toBeCloseTo(1, 14)
    expect(normCdf(-8)).toBeCloseTo(6.220960574271786e-16, 20)
  })

  it('is symmetric', () => {
    for (const x of [0.1, 0.5, 1.3, 2.7, 4.2, 6.9, 7.5]) {
      expect(normCdf(x) + normCdf(-x)).toBeCloseTo(1, 14)
    }
  })
})

// Tolerances are set just above the floor where this normal CDF and the Rust
// library's diverge on deep-tail values -- around 1e-12 relative on price and
// 1e-9 on the smallest gammas. Both are many orders tighter than the 2 to 4
// decimal places the chain actually renders.
const PRICE_RTOL = 1e-10
const GREEK_RTOL = 1e-8

describe('parity with the opengreeks Rust library', () => {
  it.each(GOLDEN)('prices $label identically', ({ label, flag, F, K, t, r, iv, price }) => {
    expectClose(black76Price(flag, F, K, t, r, iv), price, PRICE_RTOL, `${label} price`)
  })

  it.each(GOLDEN)('recovers implied volatility for $label', ({
    label,
    flag,
    F,
    K,
    t,
    r,
    price,
    iv,
  }) => {
    const solved = impliedVolatility(price, flag, F, K, t, r)
    expect(solved, `${label}: solver returned null`).not.toBeNull()
    expect(Math.abs((solved as number) - iv), `${label} iv`).toBeLessThan(1e-6)
  })

  it.each(GOLDEN)('matches Greeks for $label', ({
    label,
    flag,
    F,
    K,
    t,
    r,
    iv,
    delta,
    gamma,
    theta,
    vega,
  }) => {
    const g = black76Greeks(flag, F, K, t, r, iv)
    expectClose(g.delta, delta, GREEK_RTOL, `${label} delta`)
    expectClose(g.gamma, gamma, GREEK_RTOL, `${label} gamma`)
    expectClose(g.theta, theta, GREEK_RTOL, `${label} theta`)
    expectClose(g.vega, vega, GREEK_RTOL, `${label} vega`)
  })

  it.each(GOLDEN)('legGreeks reproduces $label end to end from price alone', ({
    label,
    flag,
    F,
    K,
    t,
    r,
    price,
    delta,
    gamma,
    theta,
    vega,
    iv,
  }) => {
    const g = legGreeks(flag, F, K, t, r * 100, price)
    expect(g, `${label}: legGreeks returned null`).not.toBeNull()
    const got = g as NonNullable<typeof g>
    expectClose(got.iv, iv * 100, 1e-6, `${label} iv`)
    expectClose(got.delta, delta, 1e-6, `${label} delta`)
    expectClose(got.gamma, gamma, 1e-6, `${label} gamma`)
    expectClose(got.theta, theta, 1e-6, `${label} theta`)
    expectClose(got.vega, vega, 1e-6, `${label} vega`)
  })
})

describe('legGreeks fallbacks', () => {
  const F = 24000
  const t = 7 / 365

  it('returns null when the leg has no price', () => {
    expect(legGreeks('c', F, 24000, t, 0, 0)).toBeNull()
  })

  it('returns null when the chain has expired', () => {
    expect(legGreeks('c', F, 24000, 0, 0, 100)).toBeNull()
  })

  it('collapses an in-the-money leg priced at intrinsic to delta 1', () => {
    const g = legGreeks('c', F, 23000, t, 0, 1000)
    expect(g).toEqual({ iv: 0, delta: 1, gamma: 0, theta: 0, vega: 0 })
  })

  it('collapses an in-the-money put priced at intrinsic to delta -1', () => {
    const g = legGreeks('p', F, 25000, t, 0, 1000)
    expect(g).toEqual({ iv: 0, delta: -1, gamma: 0, theta: 0, vega: 0 })
  })

  it('collapses a leg priced below intrinsic rather than emitting noise', () => {
    const g = legGreeks('c', F, 23000, t, 0, 500)
    expect(g).toEqual({ iv: 0, delta: 1, gamma: 0, theta: 0, vega: 0 })
  })

  it('gives an unconvergeable out-of-the-money leg delta 0, not delta 1', () => {
    // Priced at or above the forward, so no volatility can reproduce it. An OTM
    // leg is worth ~0 and has ~0 delta; keying the fallback off the option type
    // alone would wrongly report a full-delta position.
    const g = legGreeks('c', F, 26000, t, 0, 25000)
    expect(g).toEqual({ iv: null, delta: 0, gamma: 0, theta: 0, vega: 0 })
  })

  it('gives a leg at the no-arbitrage bound no IV and the Greeks of its intrinsic value', () => {
    const intrinsicOnly = (delta: number) => ({ iv: null, delta, gamma: 0, theta: 0, vega: 0 })
    expect(legGreeks('c', F, 24000, t, 0, F)).toEqual(intrinsicOnly(0))
    expect(legGreeks('c', F, 20000, t, 0, F)).toEqual(intrinsicOnly(1))
    expect(legGreeks('p', F, 21000, t, 0, 21000)).toEqual(intrinsicOnly(0))
    expect(legGreeks('p', F, 26000, t, 0, 26000)).toEqual(intrinsicOnly(-1))
  })
})

/**
 * Expected values from Black-76 written with math.erfc in Python, and its
 * volatility found by bisection over sigma * sqrt(t): not from this module.
 */
describe('implied volatility above 500 percent', () => {
  const F = 24000
  const twoDays = 2 / 365
  const oneSecond = 1 / (365 * 86400)

  it('solves a call two days out at 600 percent and prices its Greeks there', () => {
    const g = legGreeks('c', F, 26400, twoDays, 0, 3328.4919055857445)
    expectClose(g?.iv ?? Number.NaN, 600, 1e-7, 'iv')
    expectClose(g?.delta ?? Number.NaN, 0.502982075865889, 1e-7, 'delta')
    expectClose(g?.gamma ?? Number.NaN, 3.742543654292068e-5, 1e-7, 'gamma')
    expectClose(g?.theta ?? Number.NaN, -1063.087468704114, 1e-7, 'theta')
    expectClose(g?.vega ?? Number.NaN, 7.087249791360761, 1e-7, 'vega')
  })

  it('solves a put at 750 percent with a 6.5 percent rate', () => {
    const sigma = impliedVolatility(3556.6056051286873, 'p', F, 21000, twoDays, 0.065)
    expectClose(sigma ?? Number.NaN, 7.5, 1e-7, 'sigma')
  })

  it('solves a stale price one second before the cut-off to its own volatility', () => {
    expectClose(
      impliedVolatility(10, 'c', F, 24000, oneSecond, 0) ?? Number.NaN,
      5.865189057812988,
      1e-7,
      'at the money'
    )
    expectClose(
      impliedVolatility(10, 'c', F, 24100, oneSecond, 0) ?? Number.NaN,
      24.91030045156195,
      1e-7,
      'out of the money'
    )
  })

  const intrinsicOnly = (delta: number) => ({ iv: null, delta, gamma: 0, theta: 0, vega: 0 })

  it('reports no IV for a leg that needs more than 500 percent with under a day left', () => {
    expect(legGreeks('c', F, 24000, oneSecond, 0, 10)).toEqual(intrinsicOnly(0))
    expect(legGreeks('c', F, 24100, oneSecond, 0, 10)).toEqual(intrinsicOnly(0))
    expect(legGreeks('c', F, 24000, oneSecond, 0, 300)).toEqual(intrinsicOnly(0))
    expect(legGreeks('c', 24100, 24000, oneSecond, 0, 140)).toEqual(intrinsicOnly(1))
  })

  it('keeps the full delta of a deep in-the-money leg five minutes out', () => {
    // 1002 is 2 points over intrinsic and solves to 618 percent (calls) and 593 (puts).
    const fiveMinutes = 300 / (365 * 86400)
    expect(legGreeks('c', F, 23000, fiveMinutes, 0, 1002)).toEqual(intrinsicOnly(1))
    expect(legGreeks('p', F, 25000, fiveMinutes, 0, 1002)).toEqual(intrinsicOnly(-1))
  })

  it('draws the line at a day: 600 percent a minute inside it has no IV, a minute outside it does', () => {
    expect(legGreeks('c', F, 24000, (86400 - 60) / (365 * 86400), 0, 2993.606214322437)).toEqual(
      intrinsicOnly(0)
    )
    const outside = legGreeks('c', F, 24000, (86400 + 60) / (365 * 86400), 0, 2995.6687874000218)
    expectClose(outside?.iv ?? Number.NaN, 600, 1e-7, 'iv a minute outside a day')
  })

  it('draws the line at 500 percent inside the day', () => {
    const oneHour = 3600 / (365 * 86400)
    expectClose(
      legGreeks('c', F, 24000, oneHour, 0, 460.29890233814695)?.iv ?? Number.NaN,
      450,
      1e-7,
      'iv at 450 percent an hour out'
    )
    expect(legGreeks('c', F, 24000, oneHour, 0, 562.5607912082596)).toEqual(intrinsicOnly(0))
  })

  it('finds no volatility for a call at its forward or a put at its strike', () => {
    expect(impliedVolatility(F, 'c', F, 24000, twoDays, 0)).toBeNull()
    expect(impliedVolatility(21000, 'p', F, 21000, twoDays, 0)).toBeNull()
  })
})

describe('priceForGreeks', () => {
  it('prefers the mid when the book is two-sided', () => {
    expect(priceForGreeks(100, 99, 101)).toBe(100)
    expect(priceForGreeks(100, 98, 102)).toBe(100)
    expect(priceForGreeks(90, 99, 101)).toBe(100)
  })

  it('falls back to LTP when the book is missing or one-sided', () => {
    expect(priceForGreeks(95, 0, 0)).toBe(95)
    expect(priceForGreeks(95, 99, 0)).toBe(95)
    expect(priceForGreeks(95, 0, 101)).toBe(95)
    expect(priceForGreeks(95, undefined, undefined)).toBe(95)
  })

  it('falls back to LTP when the book is crossed', () => {
    expect(priceForGreeks(95, 102, 98)).toBe(95)
  })

  it('returns 0 when there is nothing usable', () => {
    expect(priceForGreeks(0, 0, 0)).toBe(0)
    expect(priceForGreeks(undefined, undefined, undefined)).toBe(0)
  })
})

/**
 * The cases the server's `services/parity_forward.py` answers in
 * `test/test_parity_forward.py`. Each forward is written out by hand from
 * put-call parity, so the page and the server cannot drift apart.
 */
interface ParityVector {
  name: string
  atm_strike: number
  underlying_ltp: number
  years_to_expiry: number
  /** [strike, call price, put price], 0 for an unpriced leg */
  pairs: [number, number, number][]
  /** null when the ATM pair has no price and the underlying is the forward */
  forward: number | null
  source: ForwardSource
}

const PARITY_VECTORS = (
  JSON.parse(
    readFileSync(
      resolve(
        dirname(fileURLToPath(import.meta.url)),
        '../../../test/fixtures/parity_forward/vectors.json'
      ),
      'utf-8'
    )
  ) as { vectors: ParityVector[] }
).vectors

describe('forwardFromParity', () => {
  it('recovers the forward from the ATM legs', () => {
    // A NIFTY future 80 points over spot: parity must find it, not the spot LTP.
    const legs = [{ strike: 24000, cePrice: 350, pePrice: 270 }]
    expect(forwardFromParity(legs, 24000, 23950, 7 / 365)).toEqual({
      price: 24080,
      source: 'atm_pair',
    })
  })

  it('falls back to the underlying LTP when an ATM leg is unpriced', () => {
    const underlying = { price: 23950, source: 'underlying' }
    const week = 7 / 365
    expect(
      forwardFromParity([{ strike: 24000, cePrice: 0, pePrice: 270 }], 24000, 23950, week)
    ).toEqual(underlying)
    expect(
      forwardFromParity([{ strike: 24000, cePrice: 350, pePrice: 0 }], 24000, 23950, week)
    ).toEqual(underlying)
    expect(
      forwardFromParity([{ strike: 24000, cePrice: 350, pePrice: 270 }], undefined, 23950, week)
    ).toEqual(underlying)
    expect(forwardFromParity([], 24000, 23950, week)).toEqual(underlying)
  })

  it('reads every shared case', () => {
    expect(PARITY_VECTORS).toHaveLength(44)
    expect([...new Set(PARITY_VECTORS.map((vector) => vector.source))].sort()).toEqual([
      'atm_pair',
      'atm_pair_unconfirmed',
      'strikes_around_atm',
      'underlying',
    ])
  })

  it.each(PARITY_VECTORS)('$name', (vector) => {
    const legs = vector.pairs.map(([strike, cePrice, pePrice]) => ({ strike, cePrice, pePrice }))

    const forward = forwardFromParity(
      legs,
      vector.atm_strike,
      vector.underlying_ltp,
      vector.years_to_expiry
    )

    expect(forward.price).toBeCloseTo(vector.forward ?? vector.underlying_ltp, 8)
    expect(forward.source).toBe(vector.source)
  })

  it.each([
    // 2% of 20000 is 400 points either side, and half a year of carry at 10%
    // is 1000 more above the underlying, none below it.
    [0, 20390, 'atm_pair'],
    [0, 19610, 'atm_pair'],
    [0, 20410, 'atm_pair_unconfirmed'],
    [0, 19590, 'atm_pair_unconfirmed'],
    [0.5, 21390, 'atm_pair'],
    [0.5, 21410, 'atm_pair_unconfirmed'],
    [0.5, 19610, 'atm_pair'],
    [0.5, 19590, 'atm_pair_unconfirmed'],
    [0.5, 18610, 'atm_pair_unconfirmed'],
    // A time left below zero allows no carry, and takes nothing off the 2%.
    [-1, 20390, 'atm_pair'],
    [-1, 19610, 'atm_pair'],
  ])('lets the underlying vouch for 2% either side and for carry above it only: %s years, %s', (years, price, source) => {
    const legs = [{ strike: 20000, cePrice: price - 20000 + 2000, pePrice: 2000 }]

    expect(forwardFromParity(legs, 20000, 20000, years)).toEqual({ price, source })
  })

  it.each([
    // The ATM put has no price. The lower strike says 20000, and 2% of that is 400 points.
    [20000, 20390, { price: 20195, source: 'strikes_around_atm' }],
    [20000, 20410, { price: 20000, source: 'underlying' }],
  ])('lets strikes within 2% of each other stand in for an unpriced ATM pair: %s and %s', (lower, upper, expected) => {
    const legs = [
      { strike: 19900, cePrice: lower - 19900 + 300, pePrice: 300 },
      { strike: 20000, cePrice: 250, pePrice: 0 },
      { strike: 20100, cePrice: upper - 20100 + 300, pePrice: 300 },
    ]

    expect(forwardFromParity(legs, 20000, 20000, 0)).toEqual(expected)
  })

  it.each([
    // Two strikes that agree may both be old, so they are held to the
    // underlying as an ATM pair is: 2% of 20000 either side, carry above it only.
    [0, 20390, true],
    [0, 19610, true],
    [0, 20410, false],
    [0, 19590, false],
    [0.5, 21390, true],
    [0.5, 21410, false],
    [0.5, 19610, true],
    [0.5, 19590, false],
    [-1, 20390, true],
    [-1, 19610, true],
  ])('holds strikes standing in for an unpriced ATM pair to the underlying: %s years, both on %s', (years, bothSay, standsIn) => {
    const legs = [
      { strike: 19900, cePrice: bothSay - 19900 + 1000, pePrice: 1000 },
      { strike: 20000, cePrice: 250, pePrice: 0 },
      { strike: 20100, cePrice: bothSay - 20100 + 1000, pePrice: 1000 },
    ]

    expect(forwardFromParity(legs, 20000, 20000, years)).toEqual(
      standsIn
        ? { price: bothSay, source: 'strikes_around_atm' }
        : { price: 20000, source: 'underlying' }
    )
  })

  it('measures the allowance from the underlying, not from the ATM strike', () => {
    // 19750 is 1.25% under the ATM strike of 20000 and 2.7% under an underlying of 20300.
    const lonePair = [{ strike: 20000, cePrice: 1750, pePrice: 2000 }]
    const unpricedAtm = [
      { strike: 19900, cePrice: 850, pePrice: 1000 },
      { strike: 20000, cePrice: 250, pePrice: 0 },
      { strike: 20100, cePrice: 650, pePrice: 1000 },
    ]

    expect(forwardFromParity(lonePair, 20000, 20300, 0)).toEqual({
      price: 19750,
      source: 'atm_pair_unconfirmed',
    })
    expect(forwardFromParity(unpricedAtm, 20000, 20300, 0)).toEqual({
      price: 20300,
      source: 'underlying',
    })
  })

  it.each([
    // Two strikes vote against an ATM pair on 21000. The lower says 20000, and
    // 2% of that is 400 points: a second within it makes a majority of the
    // three priced pairs, one outside it does not.
    [20390, 20195, 'strikes_around_atm'],
    [20410, 21000, 'atm_pair_unconfirmed'],
  ])('outvotes the ATM pair only with strikes within 2% of each other: %s', (second, price, source) => {
    const legs = [
      { strike: 19900, cePrice: 400, pePrice: 300 },
      { strike: 20000, cePrice: 3000, pePrice: 2000 },
      { strike: 20100, cePrice: second - 20100 + 300, pePrice: 300 },
    ]

    expect(forwardFromParity(legs, 20000, 20000, 0)).toEqual({ price, source })
  })
})

describe('yearsToExpiry', () => {
  it('returns 0 for a missing or past expiry', () => {
    expect(yearsToExpiry(undefined)).toBe(0)
    expect(yearsToExpiry(null)).toBe(0)
    expect(yearsToExpiry(Math.floor(Date.now() / 1000) - 60)).toBe(0)
  })

  it('measures a week out in years', () => {
    const weekAway = Math.floor(Date.now() / 1000) + 7 * 86400
    expect(yearsToExpiry(weekAway)).toBeCloseTo(7 / 365, 5)
  })

  it('applies the server clock offset', () => {
    // The offset is serverNow - clientNow. A negative offset means the client
    // clock runs fast, so the corrected "now" moves earlier and more time
    // remains to expiry, not less.
    const expiry = Math.floor(Date.now() / 1000) + 7 * 86400
    expect(yearsToExpiry(expiry, -86400 * 1000)).toBeCloseTo(8 / 365, 5)
    expect(yearsToExpiry(expiry, 86400 * 1000)).toBeCloseTo(6 / 365, 5)
    expect(yearsToExpiry(expiry, 0)).toBeCloseTo(7 / 365, 5)
  })
})

describe('chainGreeks', () => {
  const F = 24000
  const t = 30 / 365

  it('computes both sides of a ladder', () => {
    const legs = [23800, 24000, 24200].map((strike) => ({
      strike,
      cePrice: black76Price('c', F, strike, t, 0, 0.15),
      pePrice: black76Price('p', F, strike, t, 0, 0.15),
    }))

    const out = chainGreeks(legs, F, t, 0)
    expect(out).toHaveLength(3)
    for (const row of out) {
      expect(row.ce?.iv).toBeCloseTo(15, 4)
      expect(row.pe?.iv).toBeCloseTo(15, 4)
    }
    // Both deltas fall as strikes rise: the call moves out of the money toward
    // 0, and the put moves into the money toward -1.
    expect(out[0].ce?.delta).toBeGreaterThan(out[2].ce?.delta as number)
    expect(out[0].pe?.delta).toBeGreaterThan(out[2].pe?.delta as number)
    expect(out[2].pe?.delta).toBeLessThan(-0.5)
    expect(out[0].pe?.delta).toBeGreaterThan(-0.5)
  })

  it('holds put-call parity: call delta minus put delta is the discount factor', () => {
    const legs = [{ strike: 24200, cePrice: 0, pePrice: 0 }]
    legs[0].cePrice = black76Price('c', F, 24200, t, 0, 0.15)
    legs[0].pePrice = black76Price('p', F, 24200, t, 0, 0.15)
    const [row] = chainGreeks(legs, F, t, 0)
    expect((row.ce as { delta: number }).delta - (row.pe as { delta: number }).delta).toBeCloseTo(
      1,
      9
    )
    expect(row.ce?.gamma).toBeCloseTo(row.pe?.gamma as number, 12)
    expect(row.ce?.vega).toBeCloseTo(row.pe?.vega as number, 10)
  })

  it('returns nulls rather than throwing when the forward or tenor is unusable', () => {
    const legs = [{ strike: 24000, cePrice: 100, pePrice: 100 }]
    expect(chainGreeks(legs, 0, t, 0)).toEqual([{ ce: null, pe: null }])
    expect(chainGreeks(legs, F, 0, 0)).toEqual([{ ce: null, pe: null }])
  })

  it('leaves unpriced legs null without disturbing their neighbours', () => {
    const legs = [
      { strike: 23800, cePrice: black76Price('c', F, 23800, t, 0, 0.15), pePrice: 0 },
      { strike: 24000, cePrice: 0, pePrice: black76Price('p', F, 24000, t, 0, 0.15) },
    ]
    const out = chainGreeks(legs, F, t, 0)
    expect(out[0].ce).not.toBeNull()
    expect(out[0].pe).toBeNull()
    expect(out[1].ce).toBeNull()
    expect(out[1].pe).not.toBeNull()
  })
})

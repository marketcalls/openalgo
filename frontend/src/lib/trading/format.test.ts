import { makeFormatCurrency } from '@/lib/utils'
import { afterEach, describe, expect, it } from 'vitest'
import Plotly from '@/lib/plotly-2d'
import {
  compactIndian,
  fmtPrice,
  fmtShownPrice,
  formatDate,
  formatDateTimeIst,
  formatIndian,
  formatPercent,
  formatRatio,
  formatStrike,
  PLOTLY_INDIAN_LOCALE,
  quoteTick,
  priceDp,
  tickDecimals,
  shownDecimals,
  snapTick,
} from './format'

describe('formatIndian', () => {
  it('groups lakhs and crores with a fixed count of decimals', () => {
    expect(formatIndian(25752.8, 2)).toBe('25,752.80')
    expect(formatIndian(12345678.9, 2)).toBe('1,23,45,678.90')
    expect(formatIndian(1800, 0)).toBe('1,800')
    expect(formatIndian(999, 0)).toBe('999')
  })

  it('keeps the minus sign in front of the grouped digits', () => {
    expect(formatIndian(-110000, 0)).toBe('-1,10,000')
    expect(formatIndian(-1234567.891, 2)).toBe('-12,34,567.89')
  })

  it('writes nothing for a missing value, as the page did for an absent field', () => {
    expect(formatIndian(undefined, 2)).toBe('')
    expect(formatIndian(null, 2)).toBe('')
    expect(formatIndian(Number.NaN, 2)).toBe('')
  })
})

describe('fmtPrice', () => {
  it('still writes a terminal price to its tick, grouped', () => {
    expect(fmtPrice(25752.8, 0.05, 25752.8)).toBe('25,752.80')
    expect(fmtPrice(1234567.5, 0.0025, 1234567.5)).toBe('12,34,567.5000')
    expect(fmtPrice(12.34567, 0.0001, 12.34567)).toBe('12.3457')
  })


  it('handles scientific notation and very small decimal ticks exactly', () => {
    expect(tickDecimals(1e-8)).toBe(8)
    expect(snapTick(1.23456789e-7, 1e-8)).toBe(1.2e-7)
    expect(snapTick(1.25e-7, 1e-8)).toBe(1.3e-7)
    expect(fmtPrice(1.23456789e-7, 1e-8, 1.23456789e-7)).toBe('0.00000012')
  })

  it('keeps the native minimum of two display decimals for coarse ticks', () => {
    expect(priceDp(1, 6123)).toBe(2)
    expect(fmtPrice(6123, 1, 6123)).toBe('6,123.00')
    expect(priceDp(0.1, 6123.4)).toBe(2)
    expect(fmtPrice(6123.4, 0.1, 6123.4)).toBe('6,123.40')
    expect(tickDecimals(1)).toBe(0)
    expect(tickDecimals(0.1)).toBe(1)
    expect(shownDecimals(0.000000001, 1)).toBe(8)
  })

  it('infers display precision from a fractional reference when tick metadata is missing', () => {
    expect(priceDp(undefined, 2.1234)).toBe(4)
    expect(fmtPrice(2.1234, undefined, 2.1234)).toBe('2.1234')
    expect(priceDp(null, 0.00001234)).toBe(8)
    expect(fmtPrice(0.00001234, null, 0.00001234)).toBe('0.00001234')
    expect(fmtPrice(2, undefined, 0.00001234)).toBe('2.00000000')
    expect(fmtPrice(123.456789, 0, 123.456789)).toBe('123.456789')
  })
})

describe('fmtShownPrice', () => {
  it.each([
    ['NSE', 3071.2, '3,071.20'],
    ['NSE', 2921.75, '2,921.75'],
    ['NSE', 0.85, '0.85'],
    ['BSE', 1234567.5, '12,34,567.50'],
    ['NSE_INDEX', 24191, '24,191.00'],
    ['BSE_INDEX', 80123.45, '80,123.45'],
    ['NFO', 0.05, '0.05'],
    ['NFO', 245.35, '245.35'],
    ['MCX', 6123, '6,123.00'],
    ['MCX', 76543, '76,543.00'],
  ])('writes a %s price of %s as the cards always did: %s', (exchange, price, shown) => {
    expect(fmtShownPrice(price, quoteTick(exchange), price)).toBe(shown)
  })

  it.each([
    ['CDS', 84.1225, '84.1225'],
    ['CDS', 0.1475, '0.1475'],
    ['BCD', 0.0025, '0.0025'],
    ['CRYPTO', 9876543.5, '98,76,543.50'],
    ['CRYPTO', 0.1475, '0.1475'],
    ['CRYPTO', 0.00001234, '0.00001234'],
    ['CRYPTO', 0, '0.00'],
  ])('keeps the figures of a %s price of %s: %s', (exchange, price, shown) => {
    expect(fmtShownPrice(price, quoteTick(exchange), price)).toBe(shown)
  })

  it("takes an instrument's own tick over its exchange's, never cutting below two decimals", () => {
    expect(shownDecimals(0.0025, 0.1475)).toBe(4)
    expect(shownDecimals(1, 6123)).toBe(2)
    expect(shownDecimals(0.00000001, 0.5)).toBe(8)
    expect(shownDecimals(undefined, -0.000123)).toBe(7)
  })

  it('gives a crypto price of one or more the decimals it is written with, at least two', () => {
    expect(fmtShownPrice(2.1234, undefined, 2.1234)).toBe('2.1234')
    expect(fmtShownPrice(2.1235, quoteTick('CRYPTO'), 2.1234)).toBe('2.1235')
    expect(fmtShownPrice(98765.4321, undefined, 98765.4321)).toBe('98,765.4321')
    expect(fmtShownPrice(61234, undefined, 61234)).toBe('61,234.00')
    expect(shownDecimals(undefined, 1.23456789123)).toBe(8)
  })

  it('writes every price of one instrument with the decimals of its reference', () => {
    expect(fmtShownPrice(0.00002, undefined, 0.00001234)).toBe('0.00002000')
    expect(fmtShownPrice(2, undefined, 0.00001234)).toBe('2.00000000')
  })
})

describe('formatStrike', () => {
  it('writes a whole strike without decimals and a fractional one with its own', () => {
    expect(formatStrike(25750)).toBe('25,750')
    expect(formatStrike(100000)).toBe('1,00,000')
    expect(formatStrike(292.5)).toBe('292.5')
    expect(formatStrike(97.25)).toBe('97.25')
  })
})

describe('formatPercent', () => {
  it('pads to the decimals asked for, so 31.7 and 36.28 line up', () => {
    expect(formatPercent(31.7, 2)).toBe('31.70%')
    expect(formatPercent(36.28, 2)).toBe('36.28%')
    expect(formatPercent(-1.5, 2)).toBe('-1.50%')
  })

  it('writes nothing for a missing value rather than a bare percent sign', () => {
    expect(formatPercent(null, 2)).toBe('')
  })
})

describe('formatRatio', () => {
  it('writes a ratio to two decimals, and a ratio of zero as zero', () => {
    expect(formatRatio(0.53)).toBe('0.53')
    expect(formatRatio(1.1)).toBe('1.10')
    expect(formatRatio(0)).toBe('0.00')
  })

  it('writes a dash for a ratio with nothing to divide by', () => {
    expect(formatRatio(null)).toBe('-')
    expect(formatRatio(undefined)).toBe('-')
  })
})

describe('compactIndian', () => {
  it('writes large values in lakh and crore, keeping the sign', () => {
    expect(compactIndian(444071)).toBe('4.4L')
    expect(compactIndian(-259693)).toBe('-2.6L')
    expect(compactIndian(15000000)).toBe('1.5Cr')
    expect(compactIndian(-15000000)).toBe('-1.5Cr')
  })

  it('writes values below a lakh in full, grouped, instead of in thousands', () => {
    expect(compactIndian(85000)).toBe('85,000')
    expect(compactIndian(1500)).toBe('1,500')
    expect(compactIndian(-500)).toBe('-500')
  })

  it('moves to the next unit when rounding reaches it', () => {
    expect(compactIndian(99999.6)).toBe('1.0L')
    expect(compactIndian(9997000)).toBe('1.0Cr')
  })

  it('writes a value that rounds to nothing as 0, without a sign', () => {
    expect(compactIndian(0)).toBe('0')
    expect(compactIndian(-0.3)).toBe('0')
  })
})

describe('formatDateTimeIst', () => {
  it('writes the moment day first on the Indian clock', () => {
    expect(formatDateTimeIst(Date.UTC(2026, 11, 7, 4, 45))).toBe('07 Dec 2026, 10:15')
    expect(formatDateTimeIst(new Date(Date.UTC(2021, 6, 12, 3, 30)))).toBe('12 Jul 2021, 09:00')
  })

  it('takes the Indian date when UTC is still on the day before', () => {
    expect(formatDateTimeIst(Date.UTC(2026, 11, 6, 19, 0))).toBe('07 Dec 2026, 00:30')
  })
})

describe('formatDate', () => {
  it('writes a reported date day first, with or without its year', () => {
    expect(formatDate('2021-12-07')).toBe('7 Dec 2021')
    expect(formatDate('2026-03-31')).toBe('31 Mar 2026')
    expect(formatDate('2021-12-10', false)).toBe('10 Dec')
  })

  it('returns anything that is not a plain date as it came', () => {
    expect(formatDate('ongoing')).toBe('ongoing')
    expect(formatDate('2021-13-01')).toBe('2021-13-01')
    expect(formatDate(null)).toBe('')
  })
})

describe('PLOTLY_INDIAN_LOCALE', () => {
  const hosts: HTMLDivElement[] = []

  afterEach(() => {
    for (const host of hosts.splice(0)) {
      Plotly.purge(host)
      host.remove()
    }
  })

  it('makes a grouped Plotly axis read in lakhs and crores', async () => {
    const host = document.createElement('div')
    document.body.appendChild(host)
    hosts.push(host)
    await Plotly.newPlot(
      host,
      [{ type: 'bar', x: [0, 1, 2], y: [0, 6000000, 12000000] }],
      { width: 600, height: 400, yaxis: { tickformat: ',' } },
      PLOTLY_INDIAN_LOCALE
    )
    const ticks = Array.from(host.querySelectorAll('.ytick text'), (t) => t.textContent)
    expect(ticks).toContain('20,00,000')
    expect(ticks).toContain('1,00,00,000')
  })
})


describe('tick-aware order price precision', () => {
  it('snaps option prices to six- and four-decimal contract ticks', () => {
    expect(snapTick(0.1234567, 0.000001)).toBe(0.123457)
    expect(snapTick(0.1234554, 0.000001)).toBe(0.123455)
    expect(snapTick(0.1234576, 0.000001)).toBe(0.123458)
    expect(snapTick(12.34567, 0.0001)).toBe(12.3457)
    expect(snapTick(6123.6, 1)).toBe(6124)
    expect(snapTick(-1.5, 1)).toBe(-1)
  })

  it('preserves a supplied price when tick metadata is unavailable', () => {
    expect(snapTick(0.12345678, undefined)).toBe(0.12345678)
    expect(fmtPrice(0.12345678, undefined, 0.12345678)).toBe('0.12345678')
  })
})


describe('currency formatter compatibility', () => {
  it('keeps the existing two-decimal currency output for one-argument calls', () => {
    const formatINR = makeFormatCurrency(null)
    const formatUSD = makeFormatCurrency('deltaexchange')
    expect(formatINR(1234.5)).toBe(
      new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        minimumFractionDigits: 2,
      }).format(1234.5)
    )
    expect(formatUSD(1234.5)).toBe(
      new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: 2,
      }).format(1234.5)
    )
  })

  it('uses explicit precision only when an order-price caller supplies it', () => {
    const formatINR = makeFormatCurrency(null)
    expect(formatINR(0.123456, 6)).toBe(
      new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        minimumFractionDigits: 6,
        maximumFractionDigits: 6,
      }).format(0.123456)
    )
    expect(formatINR(0.123456, undefined)).toBe(formatINR(0.123456))
    expect([1.2, 2.34567].map(formatINR)).toEqual([formatINR(1.2), formatINR(2.34567)])
  })
})

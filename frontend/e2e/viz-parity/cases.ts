/**
 * The views the parity page draws twice, once with the OpenUI reference and
 * once the way OpenAlgo draws it, from the same program.
 *
 * `same` says what must match between the two sides: `shapes` for every
 * plotted mark (slices, bars, lines, dots) and its colour, `marks` for the
 * marks' colours only, where OpenAlgo's numbers or dates are allowed to make
 * the value axis or the x labels read differently.
 */

export type Same = 'shapes' | 'marks'

export interface ParityCase {
  name: string
  same: Same
  markup: string
}

const program = (chart: string) => `root = Col([c])\nc = ${chart}`

const SHAREHOLDING =
  '[{holder: "Promoters", share: 50.3}, {holder: "FIIs", share: 22.1}, {holder: "DIIs", share: 16.4}, {holder: "Public", share: 11.2}]'

const QUARTERS =
  '[{quarter: "Q1", revenue: 412, profit: 96}, {quarter: "Q2", revenue: 455, profit: 104}, {quarter: "Q3", revenue: 498, profit: 121}, {quarter: "Q4", revenue: 530, profit: 133}]'

const MONTHS =
  '[{month: "Jul", nifty: 412, bank: 380}, {month: "Aug", nifty: 398, bank: 371}, {month: "Sep", nifty: 431, bank: 402}, {month: "Oct", nifty: 447, bank: 415}, {month: "Nov", nifty: 462, bank: 441}, {month: "Dec", nifty: 455, bank: 450}]'

const RISK =
  '[{beta: 0.6, ret: 8.2, vol: 11.4}, {beta: 0.8, ret: 10.1, vol: 13.9}, {beta: 1.0, ret: 12.4, vol: 15.2}, {beta: 1.2, ret: 13.8, vol: 18.6}, {beta: 1.4, ret: 15.1, vol: 21.3}]'

const DAYS =
  '[{date: "2026-12-07", close: 412}, {date: "2026-12-08", close: 418}, {date: "2026-12-09", close: 409}, {date: "2026-12-10", close: 425}, {date: "2026-12-11", close: 431}]'

const TURNOVER =
  '[{segment: "Cash", turnover: 98500000}, {segment: "F&O", turnover: 452000000}, {segment: "Currency", turnover: 12400000}, {segment: "Commodity", turnover: 31800000}]'

export const CHART_CASES: readonly ParityCase[] = [
  {
    name: 'donut',
    same: 'shapes',
    markup: program(`Chart("donut", ${SHAREHOLDING}, "holder", ["share"], "percent")`),
  },
  {
    name: 'pie',
    same: 'shapes',
    markup: program(`Chart("pie", ${SHAREHOLDING}, "holder", ["share"], "number")`),
  },
  {
    name: 'bar',
    same: 'shapes',
    markup: program(`Chart("bar", ${QUARTERS}, "quarter", ["revenue", "profit"])`),
  },
  {
    name: 'bar-stacked',
    same: 'shapes',
    markup: program(`Chart("bar", ${QUARTERS}, "quarter", ["revenue", "profit"], null, true)`),
  },
  {
    name: 'line',
    same: 'shapes',
    markup: program(`Chart("line", ${MONTHS}, "month", ["nifty", "bank"])`),
  },
  {
    name: 'area',
    same: 'shapes',
    markup: program(`Chart("area", ${MONTHS}, "month", ["nifty"])`),
  },
  {
    name: 'scatter',
    same: 'shapes',
    markup: program(`Chart("scatter", ${RISK}, "beta", ["ret", "vol"])`),
  },
  {
    name: 'line-dates',
    same: 'marks',
    markup: program(`Chart("line", ${DAYS}, "date", ["close"])`),
  },
  {
    name: 'bar-crore',
    same: 'marks',
    markup: program(`Chart("bar", ${TURNOVER}, "segment", ["turnover"])`),
  },
]

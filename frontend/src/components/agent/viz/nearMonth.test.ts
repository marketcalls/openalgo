import { describe, expect, it } from 'vitest'
import { nearMonthHeading, nearMonthOf, readNearMonths } from './nearMonth'

describe('readNearMonths', () => {
  it('reads each entry, upper-cased, and drops the malformed ones', () => {
    expect(
      readNearMonths([
        { from: 'crudeoil', symbol: 'crudeoil19dec26fut', exchange: 'mcx', expiry: '19-DEC-26' },
        { from: 'NIFTY', symbol: 'NIFTY30DEC26FUT' },
        'CRUDEOIL',
        null,
      ])
    ).toEqual([
      { from: 'CRUDEOIL', symbol: 'CRUDEOIL19DEC26FUT', exchange: 'MCX', expiry: '19-DEC-26' },
    ])
    expect(readNearMonths(undefined)).toEqual([])
    expect(readNearMonths({ from: 'CRUDEOIL' })).toEqual([])
  })
})

describe('nearMonthHeading', () => {
  const months = readNearMonths([{ from: 'NIFTY', symbol: 'NIFTY30DEC26FUT', exchange: 'NFO' }])

  it('names the contract as the near month of the underlying asked for', () => {
    expect(nearMonthHeading(months, 'NIFTY30DEC26FUT', 'NFO')).toBe(
      'NIFTY, near month: NIFTY30DEC26FUT'
    )
    expect(nearMonthOf(months, 'nifty30dec26fut', 'nfo')?.from).toBe('NIFTY')
  })

  it('leaves any other contract, or the same one on another exchange, as it is', () => {
    expect(nearMonthHeading(months, 'BANKNIFTY30DEC26FUT', 'NFO')).toBe('BANKNIFTY30DEC26FUT')
    expect(nearMonthHeading(months, 'NIFTY30DEC26FUT', 'BFO')).toBe('NIFTY30DEC26FUT')
  })
})

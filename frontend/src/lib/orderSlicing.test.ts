import { describe, expect, it } from 'vitest'
import { extractSlicedErrorReply, formatSlicedOrderOutcome, planOrderSlices } from './orderSlicing'

describe('planOrderSlices', () => {
  it('floors the freeze limit to whole lots and splits quantities above it', () => {
    // NIFTY: lot 65, freeze 1800 -> effective cap 27 * 65 = 1755
    expect(planOrderSlices(1950, 65, 1800)).toEqual({
      isSliced: true,
      slices: 2,
      sliceQty: 1755,
      remainder: 195,
      effectiveCap: 1755,
    })
    expect(planOrderSlices(3510, 65, 1800)).toEqual({
      isSliced: true,
      slices: 2,
      sliceQty: 1755,
      remainder: 0,
      effectiveCap: 1755,
    })
    // BFO SENSEX: lot 20, freeze 1000 -> effective cap 1000
    expect(planOrderSlices(1200, 20, 1000)).toEqual({
      isSliced: true,
      slices: 2,
      sliceQty: 1000,
      remainder: 200,
      effectiveCap: 1000,
    })
  })

  it('does not slice at or under the effective cap, or when freezeQty is unconfigured', () => {
    expect(planOrderSlices(1755, 65, 1800)).toEqual({
      isSliced: false,
      slices: 1,
      sliceQty: 1755,
      remainder: 0,
      effectiveCap: 1755,
    })
    expect(planOrderSlices(2000, 100, 0)).toEqual({
      isSliced: false,
      slices: 1,
      sliceQty: 2000,
      remainder: 0,
      effectiveCap: 0,
    })
    // Freeze limit below one lot cannot produce a positive whole-lot cap.
    expect(planOrderSlices(65, 65, 40)).toEqual({
      isSliced: false,
      slices: 1,
      sliceQty: 65,
      remainder: 0,
      effectiveCap: 0,
    })
    // Zero quantity produces zero slices without dividing by zero.
    expect(planOrderSlices(0, 65, 1800)).toEqual({
      isSliced: false,
      slices: 0,
      sliceQty: 0,
      remainder: 0,
      effectiveCap: 1755,
    })
  })
})

describe('formatSlicedOrderOutcome', () => {
  it('formats single and multi-slice successes without protocol jargon', () => {
    const single = formatSlicedOrderOutcome({ status: 'success', orderid: 'ORD-1' }, 65)
    expect(single).toMatchObject({
      kind: 'success',
      orderId: 'ORD-1',
      orderIds: ['ORD-1'],
      placedQty: 65,
    })
    expect(single.message).toBe('Order placed (ORD-1).')

    const multi = formatSlicedOrderOutcome(
      { status: 'success', orderid: 'S1', orderids: ['S1', 'S2', 'S3', 'S4'] },
      7020
    )
    expect(multi.kind).toBe('success')
    expect(multi.orderIds).toEqual(['S1', 'S2', 'S3', 'S4'])
    expect(multi.message).toContain('4 slices')
    expect(multi.message).toContain('S1, S2, S3 and 1 more')
  })

  it('formats partial refused slices with placed count, unsent qty, and next action', () => {
    const out = formatSlicedOrderOutcome(
      {
        status: 'partial',
        orderid: 'S1',
        orderids: ['S1'],
        unsent_quantity: 195,
      },
      1950
    )
    expect(out).toMatchObject({
      kind: 'partial',
      orderId: 'S1',
      orderIds: ['S1'],
      placedQty: 1755,
      unsentQty: 195,
      uncertainQty: 0,
      hasUncertain: false,
    })
    expect(out.message).toContain('1 slice placed (1755 qty)')
    expect(out.message).toContain('195 qty was not sent')
    expect(out.message).toContain('Check the Order Book')
    expect(out.message).not.toMatch(/207|HTTP/i)
  })

  it('tells the trader to check the Order Book before retrying when any slice is uncertain', () => {
    const out = formatSlicedOrderOutcome(
      {
        status: 'partial',
        orderid: 'S1',
        orderids: ['S1'],
        uncertain_quantity: 1755,
        unsent_quantity: 195,
      },
      3705
    )
    expect(out).toMatchObject({
      kind: 'partial',
      placedQty: 1755,
      uncertainQty: 1755,
      unsentQty: 195,
      hasUncertain: true,
    })
    expect(out.message).toContain('1755 qty had no reply from the broker')
    expect(out.message).toContain('195 qty was not sent')
    expect(out.message).toContain('Check the Order Book before placing again.')
    expect(out.message).not.toMatch(/207|HTTP/i)
  })

  it('does not claim a slice was placed when slice 1 had no reply and no orderid returned', () => {
    const out = formatSlicedOrderOutcome(
      {
        status: 'partial',
        orderids: [],
        uncertain_quantity: 1755,
        unsent_quantity: 195,
      },
      1950
    )
    expect(out).toMatchObject({
      kind: 'partial',
      orderIds: [],
      placedQty: 0,
      uncertainQty: 1755,
      unsentQty: 195,
      hasUncertain: true,
    })
    expect(out.message).toBe(
      '1755 qty had no reply from the broker and 195 qty was not sent. Check the Order Book before placing again.'
    )
  })

  it('flags uncertain basket rows and aggregates row quantities when top-level totals are omitted', () => {
    const out = formatSlicedOrderOutcome({
      status: 'partial',
      results: [
        { symbol: 'A', status: 'success', orderid: 'B1' },
        {
          symbol: 'B',
          status: 'partial',
          orderid: 'B2',
          uncertain_quantity_unknown: true,
          unsent_quantity: 50,
        },
      ],
    })
    expect(out.kind).toBe('partial')
    expect(out.orderIds).toEqual(['B1', 'B2'])
    expect(out.unsentQty).toBe(50)
    expect(out.hasUncertain).toBe(true)
    expect(out.message).toContain('Check the Order Book before placing again.')
  })

  it('extracts partial and uncertain payloads from rejected HTTP errors', () => {
    expect(
      extractSlicedErrorReply({
        response: {
          data: { status: 'error', uncertain_quantity: 1755, unsent_quantity: 195 },
        },
      })
    ).toEqual({ status: 'error', uncertain_quantity: 1755, unsent_quantity: 195 })

    expect(
      extractSlicedErrorReply({
        response: { data: { status: 'error', message: 'Margin insufficient' } },
      })
    ).toBeNull()
  })
})

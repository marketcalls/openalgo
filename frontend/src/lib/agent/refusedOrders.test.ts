import { describe, expect, it } from 'vitest'
import { refusedOrders } from './refusedOrders'

describe('refused orders', () => {
  it("says an order the broker refused, from an API model's step and an engine's", () => {
    const refusal = { status: 'error', message: 'Margin is short by 1,200.' }

    expect(
      refusedOrders([
        { id: 'a', name: 'place_order', ok: true, result: refusal },
        { id: 'b', name: 'mcp__openalgo__cancel_order', ok: true, result: JSON.stringify(refusal) },
        { id: 'c', name: 'close_position', ok: false, result: 'Traceback' },
      ])
    ).toEqual([
      { id: 'a', text: 'Place order did not go through. Margin is short by 1,200.' },
      { id: 'b', text: 'Cancel order did not go through. Margin is short by 1,200.' },
      { id: 'c', text: 'Close position did not go through. It returned an error.' },
    ])
  })

  it('leaves out orders that went through, other tools, and calls that never ran', () => {
    expect(
      refusedOrders([
        { id: 'a', name: 'place_order', ok: true, result: { status: 'success' } },
        { id: 'b', name: 'get_funds', ok: false, result: { status: 'error', message: 'x' } },
        { id: 'c', name: 'place_order', ok: false, loaded: true },
        { id: 'd', name: 'place_order' },
      ])
    ).toEqual([])
  })
})

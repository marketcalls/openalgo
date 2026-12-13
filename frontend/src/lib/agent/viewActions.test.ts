import { describe, expect, it } from 'vitest'
import { composerTextFor, orderTicketText } from './viewActions'

describe('a view action', () => {
  it('puts what @ToAssistant says in the composer', () => {
    expect(
      composerTextFor({
        type: 'continue_conversation',
        humanFriendlyMessage: '  Explain\nthe move ',
      })
    ).toBe('Explain the move')
  })

  it('fills an order request and never more', () => {
    const params = { symbol: 'nifty30dec2624000ce', exchange: 'nfo', action: 'BUY', quantity: 75 }
    expect(composerTextFor({ type: 'FillOrderTicket', params })).toBe(
      'Buy 75 units of NIFTY30DEC2624000CE on NFO at market.'
    )
    expect(orderTicketText({ ...params, action: 'SELL', quantity: 1 })).toBe(
      'Sell 1 unit of NIFTY30DEC2624000CE on NFO at market.'
    )
  })

  it.each([
    { symbol: 'SBIN', exchange: 'NSE', action: 'BUY', quantity: 0 },
    { symbol: 'SBIN', exchange: 'NSE', action: 'HOLD', quantity: 1 },
    { symbol: '', exchange: 'NSE', action: 'BUY', quantity: 1 },
    { symbol: 'SBIN', exchange: 'NSE', action: 'BUY', quantity: '1' },
  ])('refuses an order request it cannot read: %o', (params) => {
    expect(composerTextFor({ type: 'FillOrderTicket', params })).toBeNull()
  })

  it.each(['open_url', 'place_order', 'Mutation', ''])('refuses %s', (type) => {
    expect(composerTextFor({ type, params: { url: 'https://example.invalid' } })).toBeNull()
  })

  it('refuses an empty message', () => {
    expect(
      composerTextFor({ type: 'continue_conversation', humanFriendlyMessage: '   ' })
    ).toBeNull()
  })

  it('carries the values of the Form its button sits in, and only from a Form', () => {
    const formState = { $pace: 'Packed', $qty: 3, $legs: ['CE', 'PE'], $sure: true, $x: {} }
    expect(
      composerTextFor({
        type: 'continue_conversation',
        humanFriendlyMessage: 'Size the trade',
        formState,
        formName: 'f',
      })
    ).toBe('Size the trade (pace: Packed; qty: 3; legs: CE, PE; sure: yes)')
    expect(
      composerTextFor({ type: 'continue_conversation', humanFriendlyMessage: 'Ask', formState })
    ).toBe('Ask')
  })
})

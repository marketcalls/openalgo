import { beforeEach, describe, expect, it, vi } from 'vitest'

const post = vi.hoisted(() => vi.fn())
vi.mock('./client', () => ({ apiClient: {}, authClient: {}, webClient: { post } }))

import { tradingApi } from './trading'

/** The request as it leaves the browser. */
const sent = () => post.mock.calls.map(([url, body]) => `${url} ${JSON.stringify(body)}`)

describe('the mode a close is meant for', () => {
  beforeEach(() => {
    post.mockReset().mockResolvedValue({ data: { status: 'success' } })
  })

  it('goes with the request when the caller names it', async () => {
    await tradingApi.closePosition('SBIN', 'NSE', 'MIS', 'sandbox')
    await tradingApi.closeAllPositions('live')
    expect(sent()).toEqual([
      '/close_position {"symbol":"SBIN","exchange":"NSE","product":"MIS","mode":"sandbox"}',
      '/close_all_positions {"mode":"live"}',
    ])
  })

  it('is left out when the caller does not', async () => {
    await tradingApi.closePosition('SBIN', 'NSE', 'MIS')
    await tradingApi.closeAllPositions()
    expect(sent()).toEqual([
      '/close_position {"symbol":"SBIN","exchange":"NSE","product":"MIS"}',
      '/close_all_positions {}',
    ])
  })
})

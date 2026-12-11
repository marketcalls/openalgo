/**
 * A view's reads: the one route on the server, the browser's market data cache
 * for live fields, and what the Sources line is told when a read fails.
 */

import { AxiosError, AxiosHeaders } from 'axios'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { feed } from '@/test/marketDataHarness'
import {
  inert,
  keptState,
  LiveFields,
  MAX_LIVE_FIELDS,
  readView,
  SourceBook,
  saveViewState,
  UNREAD_RELEASE_MS,
  ViewReadError,
  viewToolProvider,
} from './viewData'

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))

vi.mock('@/api/client', () => ({ webClient: client }))
vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

function refusal(status: number, body: unknown): AxiosError {
  const headers = new AxiosHeaders()
  return new AxiosError('refused', String(status), undefined, undefined, {
    status,
    statusText: '',
    headers,
    config: { headers },
    data: body,
  })
}

beforeEach(() => {
  client.post.mockReset()
  client.put.mockReset()
  feed.reset()
})

describe('readView', () => {
  it('posts the chat, the name and the arguments to the one route', async () => {
    client.post.mockResolvedValue({
      data: {
        status: 'success',
        data: { quote: { ltp: 10 } },
        source: 'Quote INFY',
        as_of: 5,
        cached: true,
      },
    })

    const answer = await readView(7, 'quotes', { symbol: 'INFY', exchange: 'NSE' })

    expect(client.post).toHaveBeenCalledWith('/agent/api/view-data', {
      conversation_id: 7,
      tool: 'quotes',
      args: { symbol: 'INFY', exchange: 'NSE' },
    })
    expect(answer).toEqual({
      data: { quote: { ltp: 10 } },
      source: 'Quote INFY',
      asOf: 5,
      cached: true,
    })
  })

  it('says what the server said when it refuses, in its state', async () => {
    client.post.mockRejectedValue(
      refusal(403, { message: 'Notes only has its market tools off.', state: 'off' })
    )

    const failed = await readView(7, 'quotes', {}).catch((error) => error)

    expect(failed).toBeInstanceOf(ViewReadError)
    expect(failed.message).toBe('Notes only has its market tools off.')
    expect(failed.state).toBe('off')
  })

  it('says a rate limit is one, whatever the body', async () => {
    client.post.mockRejectedValue(refusal(429, '<html>Too Many Requests</html>'))
    const failed = await readView(7, 'quotes', {}).catch((error) => error)
    expect(failed.state).toBe('rate_limited')
    expect(failed.message).not.toContain('<html>')
  })

  it('reads nothing before the chat is saved', async () => {
    const failed = await readView(null, 'quotes', {}).catch((error) => error)
    expect(failed.state).toBe('unsaved')
    expect(client.post).not.toHaveBeenCalled()
  })
})

describe('inert', () => {
  it('turns an object shaped like a component into its text', () => {
    const planted = { type: 'element', typeName: 'Button', props: { label: 'x' }, partial: false }
    expect(inert({ rows: [planted, 1] })).toEqual({ rows: [JSON.stringify(planted), 1] })
    expect(inert({ cell: { type: 'element' } })).toEqual({ cell: '{"type":"element"}' })
    expect(inert({ type: 'stock', rows: [{ symbol: 'SBIN' }] })).toEqual({
      type: 'stock',
      rows: [{ symbol: 'SBIN' }],
    })
  })
})

describe('the tool provider', () => {
  it('answers with structured data and records the source', async () => {
    client.post.mockResolvedValue({ data: { data: { positions: [] }, source: 'Positions' } })
    const sources = new SourceBook()
    const provider = viewToolProvider(7, new LiveFields(), sources)

    const result = await provider.callTool({ name: 'positions', arguments: {} })

    expect(result.structuredContent).toEqual({ positions: [] })
    expect(result.isError).toBeUndefined()
    expect(sources.get(SourceBook.key('positions', {}))).toEqual({ label: 'Positions' })
  })

  it('answers a refused read with no figures, and the Sources line says why', async () => {
    client.post.mockRejectedValue(
      refusal(404, { message: "'x' is not something a view can read.", state: 'refused' })
    )
    const sources = new SourceBook()
    const provider = viewToolProvider(7, new LiveFields(), sources)

    const result = await provider.callTool({ name: 'x', arguments: {} })

    expect(result.structuredContent).toEqual({})
    expect(sources.get(SourceBook.key('x', {}))).toMatchObject({
      problem: "'x' is not something a view can read.",
      state: 'refused',
      stale: false,
    })
  })

  it('keeps the last figures through a passing failure, marked stale', async () => {
    const sources = new SourceBook()
    const provider = viewToolProvider(7, new LiveFields(), sources)
    client.post.mockResolvedValueOnce({ data: { data: { funds: 100 }, source: 'Funds' } })
    await provider.callTool({ name: 'funds', arguments: {} })
    client.post.mockRejectedValueOnce(refusal(429, ''))

    const result = await provider.callTool({ name: 'funds', arguments: {} })

    expect(result.structuredContent).toEqual({ funds: 100 })
    expect(sources.get(SourceBook.key('funds', {}))).toMatchObject({
      stale: true,
      state: 'rate_limited',
    })
  })

  it('never fails a Query, which would hide the whole view', async () => {
    client.post.mockRejectedValue(new Error('network'))
    const provider = viewToolProvider(7, new LiveFields(), new SourceBook())
    const result = await provider.callTool({ name: 'funds', arguments: {} })
    expect(result.isError).toBeUndefined()
  })
})

describe('live fields', () => {
  it('subscribe on the first read, tick from the cache and release on unmount', async () => {
    const live = new LiveFields()
    const sources = new SourceBook()
    const provider = viewToolProvider(7, live, sources)

    const first = await provider.callTool({
      name: 'live_ltp',
      arguments: { symbol: 'sbin', exchange: 'nse' },
    })
    expect(first.structuredContent).toMatchObject({ symbol: 'SBIN', ltp: null, waiting: true })
    expect(feed.live()).toEqual(['NSE:SBIN:LTP'])

    feed.push('SBIN', 'NSE', { ltp: 812.5 })
    const second = await provider.callTool({
      name: 'live_ltp',
      arguments: { symbol: 'SBIN', exchange: 'NSE' },
    })
    expect(second.structuredContent).toMatchObject({ ltp: 812.5, from: 'websocket' })
    expect(feed.opened).toEqual(['NSE:SBIN:LTP'])
    expect(
      sources.get(SourceBook.key('live_ltp', { symbol: 'SBIN', exchange: 'NSE' }))?.label
    ).toBe('Live SBIN NSE (market data feed)')
    expect(client.post).not.toHaveBeenCalled()

    live.release()
    expect(feed.live()).toEqual([])
  })

  it('shape depth as bids and asks with totals', () => {
    const live = new LiveFields()
    feed.push('INFY', 'NSE', {
      ltp: 1500,
      depth: { buy: [{ price: 1499.9, quantity: 10 }], sell: [{ price: 1500.1, quantity: 4 }] },
    })
    expect(live.read('live_depth', { symbol: 'INFY', exchange: 'NSE' })).toMatchObject({
      bids: [{ price: 1499.9, quantity: 10 }],
      asks: [{ price: 1500.1, quantity: 4 }],
      totalbuyqty: 10,
      totalsellqty: 4,
    })
    live.release()
  })

  it('let go of an instrument no Query has read for a while, as when a picker moves off it', () => {
    const live = new LiveFields()
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000)
    live.read('live_ltp', { symbol: 'SBIN', exchange: 'NSE' })
    now.mockReturnValue(1_000 + UNREAD_RELEASE_MS)

    live.read('live_ltp', { symbol: 'INFY', exchange: 'NSE' })

    expect(feed.live()).toEqual(['NSE:INFY:LTP'])
    now.mockRestore()
    live.release()
  })

  it('follow a bounded number of instruments in one view', () => {
    const live = new LiveFields()
    for (let index = 0; index < MAX_LIVE_FIELDS; index += 1) {
      live.read('live_ltp', { symbol: `S${index}`, exchange: 'NSE' })
    }
    expect(() => live.read('live_ltp', { symbol: 'ONE_MORE', exchange: 'NSE' })).toThrow(
      `A view follows at most ${MAX_LIVE_FIELDS} instruments live.`
    )
    expect(feed.live()).toHaveLength(MAX_LIVE_FIELDS)
    live.release()
  })

  it('refuse a read that names no instrument', () => {
    expect(() => new LiveFields().read('live_quote', { symbol: 'SBIN' })).toThrow(ViewReadError)
  })
})

describe('picked values', () => {
  it('keep only short scalar values under $ names', () => {
    expect(
      keptState({ $tf: '5m', $n: 2, form: { a: 1 }, $deep: { a: 1 }, $long: 'x'.repeat(201) })
    ).toEqual({ $tf: '5m', $n: 2 })
  })

  it('are put on the view in its chat', async () => {
    client.put.mockResolvedValue({ data: { status: 'success' } })
    expect(await saveViewState(7, '0123456789ab', { $tf: '5m' })).toBe(true)
    expect(client.put).toHaveBeenCalledWith('/agent/api/views/7/0123456789ab/state', {
      state: { $tf: '5m' },
    })
    client.put.mockRejectedValue(refusal(404, {}))
    expect(await saveViewState(7, '0123456789ab', { $tf: '5m' })).toBe(false)
  })
})

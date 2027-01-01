import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MarketDataManager } from './MarketDataManager'

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

interface ManagerHarness {
  fallbackMode: boolean
  apiKey: string | null
  enableFallbackMode: () => Promise<void>
  fetchMarketDataViaRest: () => Promise<void>
  disableFallbackMode: () => void
  startFallbackPolling: () => void
  handleMessage: (event: MessageEvent) => void
}

describe('MarketDataManager fallback sequencing', () => {
  afterEach(() => {
    MarketDataManager.resetInstance()
    vi.unstubAllGlobals()
  })

  it('does not let an old REST fallback session replace a newer WebSocket tick', async () => {
    const response = deferred<Response>()
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/v1/multiquotes') return response.promise
        if (url === '/auth/csrf-token') {
          return Promise.resolve(
            new Response(JSON.stringify({ csrf_token: 'csrf' }), { status: 200 })
          )
        }
        if (url === '/api/websocket/apikey') {
          return Promise.resolve(
            new Response(JSON.stringify({ status: 'success', api_key: 'key' }), { status: 200 })
          )
        }
        return Promise.reject(new Error(`Unexpected fetch: ${url}`))
      })
    )

    const manager = MarketDataManager.getInstance()
    const received: number[] = []
    manager.subscribe('NIFTY13AUG2624600CE', 'NFO', 'Depth', (update) => {
      if (update.data.ltp !== undefined) received.push(update.data.ltp)
    })

    const harness = manager as unknown as ManagerHarness
    harness.fallbackMode = true
    harness.apiKey = 'key'
    const pendingFallback = harness.fetchMarketDataViaRest()

    harness.handleMessage(
      new MessageEvent('message', {
        data: JSON.stringify({
          type: 'market_data',
          symbol: 'NIFTY13AUG2624600CE',
          exchange: 'NFO',
          data: { ltp: 200 },
        }),
      })
    )
    harness.disableFallbackMode()
    const startFallbackPolling = vi
      .spyOn(harness, 'startFallbackPolling')
      .mockImplementation(() => {})
    await harness.enableFallbackMode()
    expect(startFallbackPolling).toHaveBeenCalledOnce()
    response.resolve(
      new Response(
        JSON.stringify({
          status: 'success',
          results: [
            {
              symbol: 'NIFTY13AUG2624600CE',
              exchange: 'NFO',
              data: { ltp: 100 },
            },
          ],
        })
      )
    )
    await pendingFallback

    expect(received).toEqual([200])
    expect(manager.getCachedData('NIFTY13AUG2624600CE', 'NFO')).toMatchObject({
      data: { ltp: 200 },
      updateSource: 'websocket',
    })
  })
})

describe('MarketDataManager reconnect', () => {
  class FakeSocket {
    static OPEN = 1
    static CONNECTING = 0
    static made: FakeSocket[] = []
    readyState = 1
    sent: string[] = []
    onopen: (() => Promise<void>) | null = null
    onclose: ((event: { code: number; wasClean: boolean }) => void) | null = null
    onmessage: ((event: { data: string }) => void) | null = null
    constructor() {
      FakeSocket.made.push(this)
    }
    send(message: string) {
      this.sent.push(message)
    }
    close() {}
    accept() {
      this.onmessage?.({ data: JSON.stringify({ type: 'auth', status: 'success' }) })
    }
    subscribed() {
      const sent = this.sent.map((message) => JSON.parse(message))
      return sent.filter((message) => message.action === 'subscribe')
    }
  }

  let currentKey = ''

  async function openSocket(): Promise<FakeSocket> {
    await vi.waitFor(() => expect(FakeSocket.made.at(-1)?.onopen).toBeTruthy())
    const socket = FakeSocket.made.at(-1) as FakeSocket
    await socket.onopen?.()
    return socket
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    FakeSocket.made = []
    currentKey = 'old-key'
    vi.stubGlobal('WebSocket', FakeSocket)
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const answers: Record<string, object> = {
          '/auth/csrf-token': { csrf_token: 'csrf' },
          '/api/websocket/config': { status: 'success', websocket_url: 'ws://127.0.0.1:1' },
          '/api/websocket/apikey': { status: 'success', api_key: currentKey },
        }
        return Promise.resolve(new Response(JSON.stringify(answers[String(input)])))
      })
    )
  })

  afterEach(() => {
    MarketDataManager.resetInstance()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('signs in with the current key and its symbols after the feed ends a replaced one', async () => {
    const manager = MarketDataManager.getInstance()
    manager.subscribe('SBIN', 'NSE', 'LTP', () => {})
    void manager.connect()
    const first = await openSocket()
    expect(JSON.parse(first.sent[0])).toMatchObject({ api_key: 'old-key' })
    first.accept()
    expect(first.subscribed()).toHaveLength(1)

    currentKey = 'new-key'
    first.onclose?.({ code: 1012, wasClean: true })
    await vi.advanceTimersByTimeAsync(1000)

    const second = await openSocket()
    expect(FakeSocket.made).toHaveLength(2)
    expect(JSON.parse(second.sent[0])).toMatchObject({ api_key: 'new-key' })
    second.accept()
    expect(second.subscribed()).toEqual(first.subscribed())
  })

  it('stays closed when the page disconnected before the feed closed it', async () => {
    const manager = MarketDataManager.getInstance()
    void manager.connect()
    const first = await openSocket()

    manager.disconnect()
    first.onclose?.({ code: 1012, wasClean: true })
    await vi.advanceTimersByTimeAsync(60_000)

    expect(FakeSocket.made).toHaveLength(1)
  })

  it('stays closed after an ordinary clean close', async () => {
    void MarketDataManager.getInstance().connect()
    const first = await openSocket()

    first.onclose?.({ code: 1000, wasClean: true })
    await vi.advanceTimersByTimeAsync(60_000)

    expect(FakeSocket.made).toHaveLength(1)
  })
})

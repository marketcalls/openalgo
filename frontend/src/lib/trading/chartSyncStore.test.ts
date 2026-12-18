/**
 * Where chart sync keeps its bookkeeping: the settled map in IndexedDB, one
 * record per account, and only three small keys per account in
 * `localStorage`, so the terminal's own saves keep the room they need.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Settled } from './chartSync'
import { ChartSyncStore } from './chartSyncStore'

/** An in-memory IndexedDB, enough for the store; `broken` refuses to open. */
function fakeIndexedDB(options: { broken?: boolean } = {}) {
  const records = new Map<string, unknown>()
  const stores = new Set<string>()
  const later = (work: () => void) => {
    void Promise.resolve().then(work)
  }
  const request = <T>(produce: () => T) => {
    const req = {
      result: undefined as T | undefined,
      error: null as unknown,
      onsuccess: null as null | (() => void),
      onerror: null as null | (() => void),
    }
    later(() => {
      try {
        req.result = produce()
        req.onsuccess?.()
      } catch (error) {
        req.error = error
        req.onerror?.()
      }
    })
    return req
  }
  const database = {
    objectStoreNames: { contains: (name: string) => stores.has(name) },
    createObjectStore: (name: string) => stores.add(name),
    transaction: () => {
      const transaction = {
        oncomplete: null as null | (() => void),
        onerror: null as null | (() => void),
        onabort: null as null | (() => void),
        error: null,
        objectStore: () => ({
          get: (key: string) => request(() => structuredClone(records.get(key))),
          put: (value: unknown, key: string) => {
            const done = request(() => {
              records.set(key, structuredClone(value))
              return key
            })
            later(() => later(() => transaction.oncomplete?.()))
            return done
          },
        }),
      }
      return transaction
    },
    close: vi.fn(),
  }
  const factory = {
    records,
    database,
    open: vi.fn(() => {
      const req = {
        result: database,
        error: options.broken ? new DOMException('blocked', 'SecurityError') : null,
        onupgradeneeded: null as null | (() => void),
        onsuccess: null as null | (() => void),
        onerror: null as null | (() => void),
        onblocked: null as null | (() => void),
      }
      later(() => {
        if (options.broken) return req.onerror?.()
        if (!stores.has('accounts')) req.onupgradeneeded?.()
        req.onsuccess?.()
      })
      return req
    }),
  }
  return factory as unknown as IDBFactory & {
    records: Map<string, unknown>
    database: typeof database
    open: ReturnType<typeof vi.fn>
  }
}

const settle = (settled: Settled, key: string, fp: string) => {
  settled.entries[key] = { fp, state: 'taken', at: '2026-11-29T00:00:00Z' }
}

beforeEach(() => localStorage.clear())
afterEach(() => vi.restoreAllMocks())

describe('the settled map', () => {
  it('is kept in IndexedDB per account, and read back by the next page', async () => {
    const idb = fakeIndexedDB()
    const first = new ChartSyncStore('alice', { indexedDB: idb })
    await first.ready
    first.update((settled) => {
      settled.workspace = 'w1'
      settle(settled, 'grid|p0|NSE:INFY', 'f1')
    })
    first.update((settled) => settle(settled, 'grid|p0|NSE:TCS', 'f2'))
    await first.flushed()
    first.close()

    const next = new ChartSyncStore('alice', { indexedDB: idb })
    await next.ready
    expect(next.settled()).toEqual({
      workspace: 'w1',
      entries: {
        'grid|p0|NSE:INFY': { fp: 'f1', state: 'taken', at: '2026-11-29T00:00:00Z' },
        'grid|p0|NSE:TCS': { fp: 'f2', state: 'taken', at: '2026-11-29T00:00:00Z' },
      },
    })
    const other = new ChartSyncStore('bob', { indexedDB: idb })
    await other.ready
    expect(other.settled()).toEqual({ entries: {} })
    expect([...idb.records.keys()]).toEqual(['alice'])
  })

  it('keeps what was settled before the database was read on top of what it held', async () => {
    const idb = fakeIndexedDB()
    idb.records.set('alice', { entries: { 'grid|p0|NSE:A': { fp: 'old', state: 'kept' } } })
    const store = new ChartSyncStore('alice', { indexedDB: idb })
    store.update((settled) => settle(settled, 'grid|p0|NSE:B', 'early'))
    await store.ready
    await store.flushed()
    expect(Object.keys(store.settled().entries).sort()).toEqual(['grid|p0|NSE:A', 'grid|p0|NSE:B'])
    expect(Object.keys((idb.records.get('alice') as Settled).entries).sort()).toEqual([
      'grid|p0|NSE:A',
      'grid|p0|NSE:B',
    ])
  })

  it('lives in memory without IndexedDB, or when it will not open', async () => {
    for (const indexedDB of [null, fakeIndexedDB({ broken: true })]) {
      const store = new ChartSyncStore('alice', { indexedDB })
      await store.ready
      store.update((settled) => settle(settled, 'grid|p0|NSE:INFY', 'f1'))
      await store.flushed()
      expect(store.settled().entries['grid|p0|NSE:INFY'].fp).toBe('f1')
    }
  })

  it('writes nothing to localStorage, however large it grows', async () => {
    const store = new ChartSyncStore('alice', { indexedDB: fakeIndexedDB() })
    await store.ready
    store.update((settled) => {
      for (let index = 0; index < 5000; index++) settle(settled, `grid|p0|NSE:S${index}`, 'f')
    })
    store.writer()
    store.setAck({ store_id: '7f3a9c01b2d4e6f8', revision: 3 })
    store.setPending({ store_id: '7f3a9c01b2d4e6f8', revision: 3, keys: ['#workspace'] })
    await store.flushed()
    expect(Object.keys(localStorage).sort()).toEqual([
      'oa-chart-sync:alice:ack',
      'oa-chart-sync:alice:pending',
      'oa-chart-sync:alice:writer',
    ])
    const used = Object.entries(localStorage).reduce(
      (sum, [key, value]) => sum + key.length + String(value).length,
      0
    )
    expect(used).toBeLessThan(400)
  })
})

describe('the three small keys', () => {
  it('mints a 16-character writer id once and keeps it', () => {
    const first = new ChartSyncStore('alice', { indexedDB: null })
    const id = first.writer()
    expect(id).toMatch(/^[A-Za-z0-9_-]{16}$/)
    expect(new ChartSyncStore('alice', { indexedDB: null }).writer()).toBe(id)
    expect(new ChartSyncStore('bob', { indexedDB: null }).writer()).not.toBe(id)
  })

  it('reads back the acknowledgement and the pending change, and nothing malformed', () => {
    const store = new ChartSyncStore('alice', { indexedDB: null })
    expect(store.ack()).toBeNull()
    store.setAck({ store_id: '7f3a9c01b2d4e6f8', revision: 41 })
    expect(store.ack()).toEqual({ store_id: '7f3a9c01b2d4e6f8', revision: 41 })
    store.setPending({ store_id: '7f3a9c01b2d4e6f8', revision: 41, keys: ['grid|p0|NSE:INFY'] })
    expect(store.pending()).toEqual({
      store_id: '7f3a9c01b2d4e6f8',
      revision: 41,
      keys: ['grid|p0|NSE:INFY'],
    })
    store.setAck(null)
    store.setPending(null)
    expect(store.ack()).toBeNull()
    expect(store.pending()).toBeNull()
    localStorage.setItem('oa-chart-sync:alice:ack', '{"store_id":3,"revision":"x"}')
    localStorage.setItem('oa-chart-sync:alice:pending', 'not json')
    expect(store.ack()).toBeNull()
    expect(store.pending()).toBeNull()
  })

  it('keeps a replaced copy in place of the acknowledgement until the next one, for the next page too', () => {
    const store = new ChartSyncStore('alice', { indexedDB: null })
    store.setAck({ store_id: '7f3a9c01b2d4e6f8', revision: 41 })
    expect(store.replaced()).toBe(false)
    store.setReplaced()
    expect(store.ack()).toBeNull()
    expect(store.replaced()).toBe(true)
    expect(new ChartSyncStore('alice', { indexedDB: null }).replaced()).toBe(true)
    expect(new ChartSyncStore('bob', { indexedDB: null }).replaced()).toBe(false)
    store.setAck({ store_id: 'b0b0b0b0b0b0b0b0', revision: 1 })
    expect(store.replaced()).toBe(false)
    expect(store.ack()).toEqual({ store_id: 'b0b0b0b0b0b0b0b0', revision: 1 })
    store.setReplaced()
    store.setAck(null)
    expect(store.replaced()).toBe(false)
    expect(Object.keys(localStorage)).toEqual([])
  })

  it('leaves no acknowledgement behind when the replaced mark cannot be written', () => {
    const store = new ChartSyncStore('alice', { indexedDB: null })
    store.setAck({ store_id: '7f3a9c01b2d4e6f8', revision: 41 })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError')
    })
    expect(() => store.setReplaced()).not.toThrow()
    expect(store.ack()).toBeNull()
    expect(store.replaced()).toBe(false)
  })

  it('writes a pending list over 8 KiB as "all"', () => {
    const store = new ChartSyncStore('alice', { indexedDB: null })
    const keys = Array.from({ length: 1000 }, (_, index) => `grid|p0|NSE:SYMBOL${index}`)
    store.setPending({ store_id: '7f3a9c01b2d4e6f8', revision: 2, keys })
    expect(store.pending()).toEqual({ store_id: '7f3a9c01b2d4e6f8', revision: 2, keys: 'all' })
    expect(localStorage.getItem('oa-chart-sync:alice:pending')!.length).toBeLessThan(8 * 1024)
  })

  it('drops a write the browser refuses, silently', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError')
    })
    const store = new ChartSyncStore('alice', { indexedDB: null })
    expect(() => store.setAck({ store_id: '7f3a9c01b2d4e6f8', revision: 1 })).not.toThrow()
    expect(() => store.setPending({ store_id: null, revision: null, keys: [] })).not.toThrow()
    // The id still holds for this page.
    const id = store.writer()
    expect(store.writer()).toBe(id)
    expect(store.ack()).toBeNull()
  })
})

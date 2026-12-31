/**
 * The save client: when the chart setup goes to the server, what each save
 * carries, and what each answer leaves behind.
 *
 * Fake timers, a mocked `fetch` standing in for the server, and a small
 * in-memory IndexedDB written here. The page is a plain object: the context
 * on screen, its workspace, and its drawings (grid entries in localStorage,
 * as the terminal keeps them).
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { WorkspacePayload } from 'openalgo-charts/workspace'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  type ChartSyncContext,
  type EntryKey,
  entryKey,
  fingerprint,
  gridEntryKeys,
  gridStorageKey,
  parseEntryKey,
  type Settled,
} from '@/lib/trading/chartSync'
import { act, renderHook } from '@/test/test-utils'
import { showToast } from '@/utils/toast'
import { CHART_SYNC_MESSAGES, type ChartSyncSources, useChartSync } from './useChartSync'

vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}))

/** The drawing tier, fetched only for a 1.9.x array: a fetch can be made to fail. */
const drawTier = vi.hoisted(() => ({ fail: false, fetches: 0 }))
vi.mock('openalgo-charts/draw', async (importOriginal) => {
  drawTier.fetches++
  if (drawTier.fail) throw new Error('The drawing tier could not be fetched')
  return importOriginal()
})

const HERE = dirname(fileURLToPath(import.meta.url))
const FIRST_RUN = JSON.parse(
  readFileSync(resolve(HERE, '../../../test/fixtures/chart_sync/put_first_run.json'), 'utf-8')
)
const ACCOUNT = 'fixture'
const STORE = '7f3a9c01b2d4e6f8'
const WS = 'ws:0c4e7d21a9b3f655' as const
const doc = (price: number) =>
  JSON.stringify({
    version: 2,
    drawings: [
      { id: `d${price}`, tool: 'horizontal-line', paneIndex: 0, points: [{ time: 60, price }] },
    ],
  })

/* ── an in-memory IndexedDB, enough for the store ─────────────────────── */

function fakeIndexedDB() {
  const records = new Map<string, unknown>()
  const stores = new Set<string>()
  const later = (work: () => void) => {
    void Promise.resolve().then(work)
  }
  const request = <T,>(produce: () => T) => {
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
    close() {},
  }
  const factory = {
    records,
    open: () => {
      const req = {
        result: database,
        onupgradeneeded: null as null | (() => void),
        onsuccess: null as null | (() => void),
        onerror: null as null | (() => void),
        onblocked: null as null | (() => void),
      }
      later(() => {
        if (!stores.has('accounts')) req.onupgradeneeded?.()
        req.onsuccess?.()
      })
      return req
    },
  }
  return factory as unknown as IDBFactory & { records: Map<string, unknown> }
}

/* ── the server ───────────────────────────────────────────────────────── */

interface Body {
  mode: string
  store_id: string | null
  base_revision: number | null
  writer: string
  library: string
  workspace_context?: string
  workspace?: WorkspacePayload
  preferences?: unknown
  custom_ids?: Record<string, string>
  drawings?: Record<string, Record<string, Record<string, unknown>>>
  acked_at?: Record<string, Record<string, Record<string, string>>>
  present?: Record<string, Record<string, string[]>>
  delete_contexts?: string[]
}

type Answer = { status: number; body?: unknown; html?: boolean }

const server = {
  storeId: STORE,
  revision: 0,
  devicesReading: false,
  bodies: [] as Body[],
  requests: [] as { url: string; init?: RequestInit }[],
  tokens: 0,
  summary: null as null | (() => Answer),
  /** Answers the next PUTs, in order, before the default one. */
  answers: [] as Array<(body: Body) => Answer | Promise<Answer>>,
  extra: {} as Record<string, unknown>,
}

const keysOf = (body: Body) =>
  Object.entries(body.drawings ?? {}).flatMap(([context, panes]) =>
    Object.entries(panes).flatMap(([pane, instruments]) =>
      Object.keys(instruments).map((instrument) =>
        entryKey(context as ChartSyncContext, pane, instrument)
      )
    )
  )

function taken(body: Body): Answer {
  server.revision++
  return {
    status: 200,
    body: {
      status: 'success',
      data: {
        store_id: server.storeId,
        revision: server.revision,
        saved_at: `2026-11-29T00:00:${String(server.revision).padStart(2, '0')}Z`,
        workspace: body.workspace ? 'taken' : 'absent',
        preferences: body.preferences ? 'taken' : 'absent',
        custom_ids: body.custom_ids ? 'taken' : 'absent',
        taken: keysOf(body).map((key) => {
          const { context, pane, instrument } = parseEntryKey(key)
          return [context, pane, instrument]
        }),
        kept: [],
        skipped: [],
        removed: [],
        removed_more: 0,
        removed_private: 0,
        removed_credentials: 0,
        devices_reading: server.devicesReading,
        ...server.extra,
      },
    },
  }
}

function respond({ status, body, html }: Answer): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => {
      if (html) throw new SyntaxError('Unexpected token <')
      return body
    },
  } as unknown as Response
}

async function fakeFetch(url: string, init?: RequestInit): Promise<Response> {
  server.requests.push({ url, init })
  if (url === '/auth/csrf-token') {
    server.tokens++
    return respond({ status: 200, body: { csrf_token: `token-${server.tokens}` } })
  }
  if (url === '/chart-sync/api/summary')
    return respond(
      server.summary?.() ?? {
        status: 200,
        body: {
          status: 'success',
          data: {
            store_id: server.storeId,
            revision: server.revision,
            saved_at: null,
            writer_id: null,
            devices_reading: server.devicesReading,
            pruned_contexts: {},
          },
        },
      }
    )
  if (url === '/chart-sync/api/state') {
    const body = JSON.parse(String(init?.body)) as Body
    server.bodies.push(body)
    const next = server.answers.shift()
    return respond(next ? await next(body) : taken(body))
  }
  return respond({ status: 404, body: {} })
}

/* ── the page ─────────────────────────────────────────────────────────── */

function workspaceAt(interval = '5m'): WorkspacePayload {
  const workspace = structuredClone(FIRST_RUN.workspace) as WorkspacePayload
  workspace.panes[0].interval = interval
  return workspace
}

const page = {
  context: 'grid' as ChartSyncContext,
  workspace: () => workspaceAt(),
  /** Entries of the named workspace or draft on screen. */
  maps: new Map<EntryKey, string>(),
  timeframes: { version: 1 as const, favorites: ['1m', '5m'], custom: [] as string[] },
  customIds: {} as Record<string, string>,
  ready: true,
  panes: ['p0', 'p1'],
  /** Entries the page cannot read now (storage refused). */
  unreadable: new Set<EntryKey>(),
}

const sources = (): ChartSyncSources | null =>
  page.ready
    ? {
        context: page.context,
        workspace: () => page.workspace(),
        entry: (key) => {
          const { context } = parseEntryKey(key)
          if (page.unreadable.has(key)) return undefined
          if (context === 'grid') return localStorage.getItem(gridStorageKey(key))
          return context === page.context ? (page.maps.get(key) ?? null) : undefined
        },
        timeframes: () => page.timeframes,
        customIds: () => page.customIds,
        gridKeys: () => gridEntryKeys(localStorage),
        contextKeys: () =>
          [...page.maps.keys()].filter((key) => parseEntryKey(key).context === page.context),
        panes: page.panes,
      }
    : null

/** Node's own process, for its unhandled-rejection event (not in the browser's types). */
const node = globalThis as unknown as {
  process: {
    on(event: string, listener: (...args: unknown[]) => void): void
    off(event: string, listener: (...args: unknown[]) => void): void
  }
}
let idb: ReturnType<typeof fakeIndexedDB>
let visibility: DocumentVisibilityState = 'visible'
const rejections = vi.fn()

function mount(account: string | null = ACCOUNT, options: { indexedDB?: IDBFactory | null } = {}) {
  return renderHook(
    (props: { account: string | null; paused?: boolean }) =>
      useChartSync({
        account: props.account,
        sources,
        paused: props.paused,
        store: { indexedDB: options.indexedDB === undefined ? idb : options.indexedDB },
      }),
    { initialProps: { account } as { account: string | null; paused?: boolean } }
  )
}

/** Let timers and the promises behind them run. */
async function wait(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}
const press = () => act(() => window.dispatchEvent(new Event('pointerdown')))
const setVisibility = (state: DocumentVisibilityState) => {
  visibility = state
  act(() => document.dispatchEvent(new Event('visibilitychange')))
}
const draw = (pane: string, instrument: string) => ({
  pane,
  change: { kind: 'stored' as const, key: `draw:${instrument}` },
})
const store = (account = ACCOUNT) => idb.records.get(account) as Settled | undefined

/** Mount with this browser's first run already acknowledged. */
async function synced(account = ACCOUNT) {
  const view = mount(account)
  await wait(100)
  expect(server.bodies.at(-1)?.mode).toBe('first_run')
  server.bodies.length = 0
  server.requests.length = 0
  return view
}

function seedAck(ack: { store_id: string; revision: number }, account = ACCOUNT) {
  localStorage.setItem(`oa-chart-sync:${account}:ack`, JSON.stringify(ack))
}

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  idb = fakeIndexedDB()
  server.storeId = STORE
  server.revision = 0
  server.devicesReading = false
  server.bodies = []
  server.requests = []
  server.tokens = 0
  server.summary = null
  server.answers = []
  server.extra = {}
  page.context = 'grid'
  page.workspace = () => workspaceAt()
  page.maps = new Map()
  page.timeframes = { version: 1, favorites: ['1m', '5m'], custom: [] }
  page.customIds = {}
  page.ready = true
  page.panes = ['p0', 'p1']
  page.unreadable = new Set()
  visibility = 'visible'
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => visibility,
  })
  vi.stubGlobal('fetch', vi.fn(fakeFetch))
  vi.mocked(showToast.info).mockClear()
  vi.mocked(showToast.error).mockClear()
  rejections.mockClear()
  window.addEventListener('unhandledrejection', rejections)
  node.process.on('unhandledRejection', rejections)
  localStorage.setItem('oa-trading-p0-draw:NSE_INDEX:NIFTY', doc(26100))
  localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1500))
  localStorage.setItem('oa-trading-p1-draw:NSE:M%26M', doc(3000))
})

afterEach(() => {
  window.removeEventListener('unhandledrejection', rejections)
  node.process.off('unhandledRejection', rejections)
  expect(rejections).not.toHaveBeenCalled()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the first run', () => {
  it('sends every grid entry as first_run once the panes are mounted, with no input, read in idle chunks', async () => {
    const idle = vi.fn((callback: () => void) => setTimeout(callback, 0))
    vi.stubGlobal('requestIdleCallback', idle)
    page.ready = false
    mount()
    await wait(3000)
    expect(server.bodies).toEqual([])
    page.ready = true
    await wait(1500)
    expect(server.bodies).toHaveLength(1)
    const body = server.bodies[0]
    expect(body.mode).toBe('first_run')
    expect(body.store_id).toBeNull()
    expect(body.workspace_context).toBe('grid')
    expect(body.workspace?.panes).toHaveLength(2)
    expect(keysOf(body).sort()).toEqual([
      'grid|p0|NSE:INFY',
      'grid|p0|NSE_INDEX:NIFTY',
      'grid|p1|NSE:M%26M',
    ])
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`)!)).toEqual({
      store_id: STORE,
      revision: 1,
    })
    expect(idle).toHaveBeenCalled()
  })

  it('still sends the drawings when the workspace cannot be built, and the workspace after the next load, as first_run', async () => {
    // A new browser: a pane with no instrument stored yet and none loaded.
    let broken = true
    page.workspace = () => {
      if (broken) throw new Error('A chart has no instrument yet')
      return workspaceAt()
    }
    const { result } = mount()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].workspace).toBeUndefined()
    expect(keysOf(server.bodies[0])).toHaveLength(3)

    // An unrelated drawing edit goes alone, as replace: never the first run's workspace.
    press()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1501))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].mode).toBe('replace')
    expect(server.bodies[1].workspace).toBeUndefined()
    expect(keysOf(server.bodies[1])).toEqual(['grid|p0|NSE:INFY'])
    // Nor is it kept for the next load as a pending replace.
    setVisibility('hidden')
    expect(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:pending`)).toBeNull()
    setVisibility('visible')

    // The pane's first load lets it be built: it goes up as the first run would have sent it.
    broken = false
    act(() => result.current.changed({ pane: 'p1', change: { kind: 'loaded' } }))
    await wait(2100)
    expect(server.bodies).toHaveLength(3)
    expect(server.bodies[2]).toMatchObject({ mode: 'first_run', store_id: STORE, base_revision: 2 })
    expect(server.bodies[2].workspace).toBeDefined()
    expect(keysOf(server.bodies[2])).toEqual([])
    await wait(60_000)
    expect(server.bodies).toHaveLength(3)
  })

  it('sends an entry the first run could not read as first_run once it can be read', async () => {
    page.unreadable.add('grid|p1|NSE:M%26M')
    const { result } = mount()
    await wait(100)
    expect(keysOf(server.bodies[0]).sort()).toEqual(['grid|p0|NSE:INFY', 'grid|p0|NSE_INDEX:NIFTY'])
    page.unreadable.clear()
    act(() => result.current.changed({ pane: 'p1', change: { kind: 'loaded' } }))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].mode).toBe('first_run')
    expect(keysOf(server.bodies[1])).toEqual(['grid|p1|NSE:M%26M'])
  })

  it('gives a leftover of the first run up to a trader change of the same part, which goes as replace', async () => {
    let broken = true
    page.workspace = () => {
      if (broken) throw new Error('A chart has no instrument yet')
      return workspaceAt('15m')
    }
    const { result } = mount()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    press()
    broken = false
    act(() => result.current.changed({ pane: 'p0', change: { kind: 'stored', key: 'interval' } }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run', 'replace'])
    expect(server.bodies[1].workspace?.panes[0].interval).toBe('15m')
    await wait(60_000)
    expect(server.bodies).toHaveLength(2)
  })

  it('also uploads the entries of a named workspace on screen, under its context', async () => {
    page.context = WS
    page.maps.set(entryKey(WS, 'p0', 'NSE:TCS'), doc(4100))
    mount()
    await wait(100)
    expect(server.bodies[0].workspace_context).toBe(WS)
    expect(keysOf(server.bodies[0])).toContain(`${WS}|p0|NSE:TCS`)
    expect(keysOf(server.bodies[0])).toContain('grid|p0|NSE:INFY')
  })

  it('goes in several requests over 1,000 entries, each chained on the last revision, acknowledged after the last', async () => {
    for (let index = 0; index < 1500; index++)
      localStorage.setItem(`oa-trading-p${index % 2}-draw:NSE:S${index}`, doc(index))
    let ackDuringFirstPart: string | null = 'unread'
    server.answers.push((body) => {
      ackDuringFirstPart = localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`)
      return taken(body)
    })
    mount()
    await wait(500)
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies.map((body) => keysOf(body).length)).toEqual([1000, 503])
    expect(server.bodies[0].workspace).toBeDefined()
    expect(server.bodies[1].workspace).toBeUndefined()
    expect(server.bodies[1]).toMatchObject({ mode: 'first_run', store_id: STORE, base_revision: 1 })
    expect(ackDuringFirstPart).toBeNull()
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`)!).revision).toBe(2)
  })

  it('splits a first run over 768 KiB by size', async () => {
    for (let index = 0; index < 30; index++)
      localStorage.setItem(
        `oa-trading-p0-draw:NSE:BIG${index}`,
        JSON.stringify({ version: 2, drawings: [{ id: `d${index}`, note: 'x'.repeat(40_000) }] })
      )
    mount()
    await wait(500)
    expect(server.bodies.length).toBeGreaterThanOrEqual(2)
    for (const request of server.requests.filter((item) => item.url === '/chart-sync/api/state'))
      expect(new TextEncoder().encode(String(request.init?.body)).length).toBeLessThanOrEqual(
        768 * 1024
      )
  })

  it('settles what the server kept, so an alert and a history load send nothing, and a later change does not carry it', async () => {
    server.answers.push((body) => {
      const answer = taken(body) as { status: number; body: { data: Record<string, unknown> } }
      answer.body.data.taken = (answer.body.data.taken as string[][]).filter(
        (item) => item[2] !== 'NSE_INDEX:NIFTY'
      )
      answer.body.data.kept = [['grid', 'p0', 'NSE_INDEX:NIFTY']]
      return answer
    })
    const { result } = mount()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(store()?.entries['grid|p0|NSE_INDEX:NIFTY'].state).toBe('kept')

    press()
    act(() => result.current.changed({ pane: 'p0', change: { kind: 'stored', key: 'alerts' } }))
    act(() => result.current.changed({ pane: 'p0', change: { kind: 'loaded' } }))
    await wait(10_000)
    expect(server.bodies).toHaveLength(1)

    page.workspace = () => workspaceAt('15m')
    act(() => result.current.changed({ pane: 'p0', change: { kind: 'stored', key: 'interval' } }))
    act(() => result.current.changed(draw('p0', 'NSE_INDEX:NIFTY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].workspace?.panes[0].interval).toBe('15m')
    expect(keysOf(server.bodies[1])).toEqual([])
  })
})

describe('when a save goes', () => {
  it('sends one PUT 2 s after a change, and one for three quick changes', async () => {
    const { result } = await synced()
    press()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1501))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(1900)
    expect(server.bodies).toHaveLength(0)
    await wait(200)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0]).toMatchObject({ mode: 'replace', store_id: STORE, base_revision: 1 })
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:INFY'])

    for (const price of [1502, 1503, 1504]) {
      localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(price))
      act(() => result.current.changed(draw('p0', 'NSE:INFY')))
      await wait(500)
    }
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(server.bodies[1].drawings?.grid.p0['NSE:INFY']).toEqual(JSON.parse(doc(1504)))
  })

  it('sends one more after a save when a change arrived during it', async () => {
    const { result } = await synced()
    press()
    let release!: () => void
    server.answers.push(
      (body) =>
        new Promise((done) => {
          release = () => done(taken(body))
        })
    )
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1601))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    localStorage.setItem('oa-trading-p1-draw:NSE:M%26M', doc(3001))
    act(() => result.current.changed(draw('p1', 'NSE:M%26M')))
    await wait(5000)
    expect(server.bodies).toHaveLength(1)
    await act(async () => release())
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(keysOf(server.bodies[1])).toEqual(['grid|p1|NSE:M%26M'])
  })

  it('sends nothing when the change left the setup as it was', async () => {
    const { result } = await synced()
    press()
    act(() => result.current.changed({ page: 'workspace' }))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    act(() => result.current.changed({ page: 'preferences' }))
    await wait(5000)
    expect(server.bodies).toEqual([])
  })

  it('waits while the page is hidden, and sends once it is visible', async () => {
    const { result } = await synced()
    press()
    setVisibility('hidden')
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(10_000)
    expect(server.bodies).toEqual([])
    setVisibility('visible')
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].workspace?.panes[0].interval).toBe('1h')
  })

  it('sends no replace before an input on the page, and sends it on the first one', async () => {
    const { result } = await synced()
    page.timeframes = { version: 1, favorites: ['1m', '5m', '1h'], custom: [] }
    act(() => result.current.changed({ page: 'preferences' }))
    await wait(10_000)
    expect(server.bodies).toEqual([])
    press()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].preferences).toEqual({
      timeframes: { version: 1, favorites: ['1m', '5m', '1h'], custom: [] },
    })
  })

  it('waits while paused, then sends what changed', async () => {
    const { result, rerender } = await synced()
    press()
    rerender({ account: ACCOUNT, paused: true })
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(10_000)
    expect(server.bodies).toEqual([])
    rerender({ account: ACCOUNT, paused: false })
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
  })

  it('sends the custom id map only with another change, never by itself', async () => {
    const { result } = await synced()
    press()
    page.customIds = { ema: 'my_ema.js' }
    act(() => result.current.changed({ page: 'custom_ids' }))
    await wait(10_000)
    expect(server.bodies).toEqual([])
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies[0].custom_ids).toEqual({ ema: 'my_ema.js' })
  })

  it('sends a removed workspace as a context to delete', async () => {
    const { result } = await synced()
    press()
    act(() => result.current.changed({ removed: 'ws:5b1d00e7c2aa9f13' }))
    await wait(2100)
    expect(server.bodies[0].delete_contexts).toEqual(['ws:5b1d00e7c2aa9f13'])
  })
})

describe('the summary at load', () => {
  it('runs the first run again over a replaced store, with acked_at only for what the old store took', async () => {
    seedAck({ store_id: STORE, revision: 9 })
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    const nifty = entryKey('grid', 'p0', 'NSE_INDEX:NIFTY')
    idb.records.set(ACCOUNT, {
      entries: {
        [infy]: { fp: fingerprint(doc(1500)), state: 'taken', at: '2026-11-20T04:01:13Z' },
        [nifty]: { fp: fingerprint(doc(26100)), state: 'kept' },
      },
    } satisfies Settled)
    server.storeId = 'b0b0b0b0b0b0b0b0'
    server.revision = 2
    mount()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].mode).toBe('first_run')
    expect(server.bodies[0].acked_at).toEqual({
      grid: { p0: { 'NSE:INFY': '2026-11-20T04:01:13Z' } },
    })
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`)!).store_id).toBe(
      'b0b0b0b0b0b0b0b0'
    )
  })

  it('sends what a named workspace off screen during the re-run had settled when it next opens, as first_run with acked_at, also after a reload', async () => {
    seedAck({ store_id: STORE, revision: 9 })
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    const sbin = entryKey(WS, 'p1', 'NSE:SBIN')
    page.maps.set(tcs, doc(4100))
    page.maps.set(sbin, doc(800))
    idb.records.set(ACCOUNT, {
      entries: {
        [tcs]: { fp: fingerprint(doc(4100)), state: 'taken', at: '2026-11-20T04:01:13Z' },
        [sbin]: { fp: fingerprint(doc(800)), state: 'kept' },
      },
    } satisfies Settled)
    server.storeId = 'b0b0b0b0b0b0b0b0'
    server.revision = 2
    const first = mount()
    await wait(100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
    expect(keysOf(server.bodies[0]).filter((key) => key.startsWith(WS))).toEqual([])

    // The page closes before the workspace is opened.
    first.unmount()
    server.bodies.length = 0
    const { result } = mount()
    await wait(100)
    expect(server.bodies).toEqual([])
    press()
    page.context = WS
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run', 'replace'])
    expect(keysOf(server.bodies[0]).sort()).toEqual([sbin, tcs].sort())
    expect(server.bodies[0].acked_at).toEqual({
      [WS]: { p0: { 'NSE:TCS': '2026-11-20T04:01:13Z' } },
    })
    expect(server.bodies[0].workspace).toBeUndefined()
    expect(server.bodies[1].workspace_context).toBe(WS)
    expect(keysOf(server.bodies[1])).toEqual([])

    // Settled by that answer: opening it again sends its workspace alone.
    page.context = 'grid'
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    page.context = WS
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual([
      'first_run',
      'replace',
      'replace',
      'replace',
    ])
    expect(server.bodies.slice(2).flatMap(keysOf)).toEqual([])
  })

  it('keeps a change waiting for a context off screen through the re-run, and sends it as replace when that context opens, the rest as first_run', async () => {
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    const sbin = entryKey(WS, 'p1', 'NSE:SBIN')
    page.context = WS
    page.maps.set(tcs, doc(4100))
    page.maps.set(sbin, doc(800))
    const { result } = await synced()
    const at = store()!.entries[sbin].at!
    press()
    page.maps.set(tcs, doc(4200))
    act(() => result.current.changed(draw('p0', 'NSE:TCS')))
    // Back on the grid before the save: the change waits for its workspace,
    // and that save is answered by another store.
    page.context = 'grid'
    act(() => result.current.changed({ page: 'context' }))
    server.storeId = 'c1c1c1c1c1c1c1c1'
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['replace', 'first_run'])
    expect(server.bodies.flatMap(keysOf).filter((key) => key.startsWith(WS))).toEqual([])

    page.context = WS
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual([
      'replace',
      'first_run',
      'first_run',
      'replace',
    ])
    expect(keysOf(server.bodies[2])).toEqual([sbin])
    expect(server.bodies[2].acked_at).toEqual({ [WS]: { p1: { 'NSE:SBIN': at } } })
    expect(server.bodies[3].workspace_context).toBe(WS)
    expect(keysOf(server.bodies[3])).toEqual([tcs])
    expect(server.bodies[3].drawings?.[WS]?.p0?.['NSE:TCS']).toEqual(JSON.parse(doc(4200)))
  })

  it('keeps a change left pending for a context off screen when the copy was replaced, through a re-run cut short, and sends it as replace when that context opens', async () => {
    seedAck({ store_id: STORE, revision: 9 })
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    page.maps.set(tcs, doc(4200))
    idb.records.set(ACCOUNT, {
      entries: {
        [tcs]: { fp: fingerprint(doc(4100)), state: 'taken', at: '2026-11-20T04:01:13Z' },
      },
    } satisfies Settled)
    localStorage.setItem(
      `oa-chart-sync:${ACCOUNT}:pending`,
      JSON.stringify({ store_id: STORE, revision: 9, keys: [tcs] })
    )
    server.storeId = 'b0b0b0b0b0b0b0b0'
    server.revision = 2
    server.answers.push(() => ({
      status: 503,
      body: { status: 'error', reason: 'check_unavailable', message: 'Chart sync is paused.' },
    }))
    const first = mount()
    await wait(100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
    // Closed before the retry: the change is kept for the next load.
    first.unmount()
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:pending`)!).keys).toEqual([
      tcs,
    ])

    server.bodies.length = 0
    const { result } = mount()
    await wait(100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
    expect(keysOf(server.bodies[0])).not.toContain(tcs)
    press()
    page.context = WS
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run', 'replace'])
    expect(server.bodies[1].drawings?.[WS]?.p0?.['NSE:TCS']).toEqual(JSON.parse(doc(4200)))
  })

  it.each([
    ['found at load', false],
    ['found in a save reply', true],
  ])('runs a re-run cut short again as one at the next load, with acked_at (%s)', async (_, inReply) => {
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    let at = '2026-11-20T04:01:13Z'
    if (inReply) {
      const view = await synced()
      press()
      at = store()!.entries[infy].at!
      server.storeId = 'c1c1c1c1c1c1c1c1'
      page.workspace = () => workspaceAt('1h')
      act(() => view.result.current.changed({ page: 'workspace' }))
      // The save is answered by another store, and the first run over it is refused.
      server.answers.push(taken, () => ({
        status: 503,
        body: { status: 'error', reason: 'check_unavailable', message: 'Chart sync is paused.' },
      }))
      await wait(2100)
      expect(server.bodies.map((body) => body.mode)).toEqual(['replace', 'first_run'])
      view.unmount()
    } else {
      seedAck({ store_id: STORE, revision: 9 })
      idb.records.set(ACCOUNT, {
        entries: { [infy]: { fp: fingerprint(doc(1500)), state: 'taken', at } },
      } satisfies Settled)
      server.storeId = 'b0b0b0b0b0b0b0b0'
      server.revision = 2
      server.answers.push(() => ({ status: 503, body: { status: 'error', reason: 'unavailable' } }))
      const view = mount()
      await wait(100)
      expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
      view.unmount()
    }
    expect(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`) ?? '').not.toContain('store_id')

    server.bodies.length = 0
    mount()
    await wait(100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
    expect(server.bodies[0].store_id).toBeNull()
    expect(server.bodies[0].acked_at?.grid?.p0?.['NSE:INFY']).toBe(at)
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:ack`)!)).toEqual({
      store_id: server.storeId,
      revision: server.revision,
    })
  })

  it('runs the first run again over a summary revision below the acknowledged one', async () => {
    seedAck({ store_id: STORE, revision: 9 })
    server.revision = 3
    mount()
    await wait(100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['first_run'])
  })

  it('runs the first run again when a save is answered by another store', async () => {
    const { result } = await synced()
    press()
    server.storeId = 'c1c1c1c1c1c1c1c1'
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies.map((body) => body.mode)).toEqual(['replace', 'first_run'])
    expect(server.bodies[1].acked_at).toBeDefined()
  })

  it('sends again the entries of a context the server pruned, the next time it is on screen', async () => {
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    page.maps.set(tcs, doc(4100))
    seedAck({ store_id: STORE, revision: 4 })
    server.revision = 4
    idb.records.set(ACCOUNT, {
      entries: { [tcs]: { fp: fingerprint(doc(4100)), state: 'taken', at: 'T' } },
    } satisfies Settled)
    server.summary = () => ({
      status: 200,
      body: {
        status: 'success',
        data: {
          store_id: STORE,
          revision: 4,
          saved_at: null,
          writer_id: null,
          devices_reading: false,
          pruned_contexts: { [WS]: '2026-11-28T00:00:00Z' },
        },
      },
    })
    const { result } = mount()
    await wait(100)
    expect(store()?.entries[tcs]).toBeUndefined()
    press()
    page.context = WS
    act(() => result.current.changed({ page: 'context' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    expect(keysOf(server.bodies[0])).toEqual([tcs])
    expect(server.bodies[0].workspace_context).toBe(WS)
  })

  it('sends a change left pending at the last close without waiting for input, when the server still matches', async () => {
    seedAck({ store_id: STORE, revision: 6 })
    server.revision = 6
    localStorage.setItem(
      `oa-chart-sync:${ACCOUNT}:pending`,
      JSON.stringify({ store_id: STORE, revision: 6, keys: ['grid|p0|NSE:INFY'] })
    )
    mount()
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:INFY'])
    expect(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:pending`)).toBeNull()
  })

  it('drops a pending change another browser beat, settles it, and does not carry it with the next save', async () => {
    seedAck({ store_id: STORE, revision: 6 })
    server.revision = 8
    localStorage.setItem(
      `oa-chart-sync:${ACCOUNT}:pending`,
      JSON.stringify({ store_id: STORE, revision: 6, keys: ['grid|p0|NSE:INFY', '#workspace'] })
    )
    const { result } = mount()
    await wait(100)
    expect(server.bodies).toEqual([])
    expect(store()?.entries['grid|p0|NSE:INFY']).toMatchObject({
      fp: fingerprint(doc(1500)),
      state: 'dropped',
    })
    press()
    page.timeframes = { version: 1, favorites: ['D'], custom: [] }
    act(() => result.current.changed({ page: 'preferences' }))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].preferences).toBeDefined()
    expect(server.bodies[0].workspace).toBeUndefined()
    expect(keysOf(server.bodies[0])).toEqual([])
  })

  it('keeps an unsent change as pending when the page is hidden', async () => {
    const { result } = await synced()
    press()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1701))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    setVisibility('hidden')
    expect(JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:pending`)!)).toEqual({
      store_id: STORE,
      revision: 1,
      keys: ['grid|p0|NSE:INFY'],
    })
  })
})

describe('what the server removed', () => {
  it('does not send an evicted entry again until its text changes, nor an emptied one it pruned', async () => {
    const { result } = await synced()
    press()
    server.extra = {
      removed: [
        { context: 'grid', pane: 'p0', instrument: 'NSE:INFY', reason: 'evicted' },
        { context: 'grid', pane: 'p1', instrument: 'NSE:M%26M', reason: 'pruned_empty' },
      ],
    }
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    expect(store()?.entries['grid|p0|NSE:INFY']).toMatchObject({
      state: 'skipped',
      reason: 'over_budget',
    })
    server.extra = {}
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    act(() => result.current.changed(draw('p1', 'NSE:M%26M')))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1801))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    expect(keysOf(server.bodies[1])).toEqual(['grid|p0|NSE:INFY'])
  })
})

describe('failures', () => {
  it('tries a part it cannot build or read again with the next history load, never on a timer', async () => {
    const { result } = await synced()
    press()
    let captures = 0
    let broken = true
    page.workspace = () => {
      captures++
      if (broken) throw new Error('A chart has no instrument yet')
      return workspaceAt('1h')
    }
    page.unreadable.add('grid|p0|NSE:INFY')
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1511))
    act(() => result.current.changed({ page: 'workspace' }))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(captures).toBe(1)
    expect(server.bodies).toEqual([])
    await wait(600_000)
    expect(captures).toBe(1)
    expect(server.bodies).toEqual([])
    // Both are still unsent changes: kept for the next load if the page closes.
    setVisibility('hidden')
    expect(
      JSON.parse(localStorage.getItem(`oa-chart-sync:${ACCOUNT}:pending`)!).keys.sort()
    ).toEqual(['#workspace', 'grid|p0|NSE:INFY'].sort())
    setVisibility('visible')

    broken = false
    page.unreadable.clear()
    act(() => result.current.changed({ pane: 'p1', change: { kind: 'loaded' } }))
    await wait(2100)
    expect(captures).toBe(2)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].mode).toBe('replace')
    expect(server.bodies[0].workspace?.panes[0].interval).toBe('1h')
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:INFY'])
    await wait(600_000)
    expect(captures).toBe(2)
    expect(server.bodies).toHaveLength(1)
  })

  it('fetches the drawing tier again with the next history load, not on a timer, when it could not be fetched', async () => {
    const { result } = await synced()
    press()
    drawTier.fail = true
    const fetches = drawTier.fetches
    localStorage.setItem(
      'oa-trading-p0-draw:NSE:SBIN',
      JSON.stringify([
        { id: 'old1', tool: 'horizontal-line', paneIndex: 0, points: [{ time: 60, price: 800 }] },
      ])
    )
    act(() => result.current.changed(draw('p0', 'NSE:SBIN')))
    await wait(2100)
    expect(drawTier.fetches).toBe(fetches + 1)
    await wait(600_000)
    expect(drawTier.fetches).toBe(fetches + 1)
    expect(server.bodies).toEqual([])
    drawTier.fail = false
    act(() => result.current.changed({ pane: 'p0', change: { kind: 'loaded' } }))
    await wait(2100)
    expect(drawTier.fetches).toBe(fetches + 2)
    // The tier itself loads from disk here, outside the fake clock.
    await act(() => vi.waitFor(() => expect(server.bodies).toHaveLength(1)))
    expect(keysOf(server.bodies[0])).toEqual(['grid|p0|NSE:SBIN'])
    expect(server.bodies[0].drawings?.grid.p0['NSE:SBIN']).toMatchObject({ version: 2 })
  })

  it('halves the request on an HTML 413 and sends again, with no toast', async () => {
    server.devicesReading = true
    for (let index = 0; index < 12; index++)
      localStorage.setItem(
        `oa-trading-p0-draw:NSE:BIG${index}`,
        JSON.stringify({ version: 2, drawings: [{ id: `d${index}`, note: 'x'.repeat(50_000) }] })
      )
    server.answers.push(() => ({ status: 413, body: '<html>413</html>', html: true }))
    mount()
    await wait(500)
    const sizes = server.requests
      .filter((item) => item.url === '/chart-sync/api/state')
      .map((item) => new TextEncoder().encode(String(item.init?.body)).length)
    expect(sizes[0]).toBeGreaterThan(384 * 1024)
    expect(sizes.slice(1).every((size) => size <= 384 * 1024)).toBe(true)
    expect(sizes.length).toBeGreaterThanOrEqual(3)
    const sent = new Set(server.bodies.slice(1).flatMap(keysOf))
    expect(sent.size).toBe(15)
    expect(showToast.info).not.toHaveBeenCalled()
    expect(showToast.error).not.toHaveBeenCalled()
  })

  it('takes a 400 as final for its body: no retry, and its parts wait for a change', async () => {
    const { result } = await synced()
    press()
    server.answers.push(() => ({
      status: 400,
      body: { status: 'error', reason: 'malformed', message: 'The chart setup could not be read.' },
    }))
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1901))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    await wait(600_000)
    expect(server.bodies).toHaveLength(1)
    expect(store()?.entries['grid|p0|NSE:INFY'].state).toBe('refused')
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(1902))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
  })

  it('resends once with a fresh token when the form token expired', async () => {
    const { result } = await synced()
    press()
    server.answers.push(() => ({
      status: 400,
      body: { status: 'error', reason: 'csrf', message: 'Your session form token expired.' },
    }))
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    const tokens = server.requests
      .filter((item) => item.url === '/chart-sync/api/state')
      .map((item) => (item.init?.headers as Record<string, string>)['X-CSRFToken'])
    expect(tokens[0]).not.toBe(tokens[1])
    expect(store()?.workspace).toBeDefined()
  })

  it('retries a 503 after 5 s, 15 s, 60 s and 5 minutes, then waits for the next change', async () => {
    const { result } = await synced()
    press()
    const unavailable = () => ({
      status: 503,
      body: { status: 'error', reason: 'check_unavailable', message: 'Chart sync is paused.' },
    })
    for (let index = 0; index < 5; index++) server.answers.push(unavailable)
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    for (const [delay, count] of [
      [5_000, 2],
      [15_000, 3],
      [60_000, 4],
      [300_000, 5],
    ])
      await wait(delay).then(() => expect(server.bodies).toHaveLength(count))
    await wait(3_600_000)
    expect(server.bodies).toHaveLength(5)
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(6)
    expect(store()?.workspace).toBeDefined()
  })

  it('retries a conflict at once, and stops on a lost session until the page loads again', async () => {
    const { result } = await synced()
    press()
    server.answers.push(() => ({
      status: 409,
      body: { status: 'error', message: 'Saved from another window.' },
    }))
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
    server.answers.push(() => ({ status: 401, body: { error: 'session_expired' } }))
    page.workspace = () => workspaceAt('D')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies).toHaveLength(3)
    page.workspace = () => workspaceAt('1m')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(600_000)
    expect(server.bodies).toHaveLength(3)
  })

  it('says nothing on screen while no device reads charts', async () => {
    server.devicesReading = false
    const { result } = await synced()
    press()
    server.extra = {
      removed_credentials: 1,
      skipped: [{ context: 'grid', pane: 'p0', instrument: 'NSE:INFY', reason: 'too_large' }],
    }
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(2001))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    server.extra = {}
    for (let index = 0; index < 10; index++)
      server.answers.push(() => ({ status: 503, body: { status: 'error', reason: 'unavailable' } }))
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    for (const delay of [5_000, 15_000, 60_000, 300_000]) await wait(delay)
    expect(result.current.devicesReading).toBe(false)
    expect(showToast.info).not.toHaveBeenCalled()
    expect(showToast.error).not.toHaveBeenCalled()
  })

  it("says the design's sentences once per page while a device reads charts", async () => {
    server.devicesReading = true
    const { result } = await synced()
    expect(result.current.devicesReading).toBe(true)
    press()
    server.extra = {
      removed_credentials: 1,
      skipped: [{ context: 'grid', pane: 'p0', instrument: 'NSE:INFY', reason: 'too_large' }],
    }
    for (const price of [2101, 2102]) {
      localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(price))
      act(() => result.current.changed(draw('p0', 'NSE:INFY')))
      await wait(2100)
    }
    expect(server.bodies).toHaveLength(2)
    expect(
      vi
        .mocked(showToast.info)
        .mock.calls.map((call) => call[0])
        .sort()
    ).toEqual([CHART_SYNC_MESSAGES.credential, CHART_SYNC_MESSAGES.drawings('INFY')].sort())
    server.extra = {}
    for (let index = 0; index < 10; index++)
      server.answers.push(() => ({ status: 503, body: { status: 'error', reason: 'unavailable' } }))
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    for (const delay of [5_000, 15_000, 60_000, 300_000]) await wait(delay)
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(showToast.error).toHaveBeenCalledExactlyOnceWith(CHART_SYNC_MESSAGES.failing)
  })
})

describe('where the bookkeeping lives', () => {
  it('keeps only its three small keys in localStorage, so the terminal still saves a drawing at the quota', async () => {
    const quota = 200_000
    const setItem = Storage.prototype.setItem
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (
      this: Storage,
      key: string,
      value: string
    ) {
      let used = 0
      for (let index = 0; index < this.length; index++) {
        const name = this.key(index)!
        if (name !== key) used += name.length + (this.getItem(name)?.length ?? 0)
      }
      if (used + key.length + value.length > quota)
        throw new DOMException('The quota has been exceeded.', 'QuotaExceededError')
      setItem.call(this, key, value)
    })
    for (let index = 0; index < 300; index++)
      localStorage.setItem(`oa-trading-p0-draw:NSE:Q${index}`, doc(index))
    // Filled to the quota, leaving room for one drawing write.
    const drawing = doc(99999)
    let filler = 0
    while (true) {
      try {
        localStorage.setItem(`filler-${filler}`, 'z'.repeat(2000))
        filler++
      } catch {
        break
      }
    }
    localStorage.removeItem(`filler-${filler - 1}`)
    const before = new Set(Object.keys(localStorage))
    const { result } = mount()
    await wait(200)
    press()
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    expect(server.bodies.length).toBeGreaterThanOrEqual(1)
    const added = Object.keys(localStorage).filter((key) => !before.has(key))
    expect(added.every((key) => /^oa-chart-sync:fixture:(writer|ack|pending)$/.test(key))).toBe(
      true
    )
    expect(() => localStorage.setItem('oa-trading-p0-draw:NSE:INFY', drawing)).not.toThrow()
    expect(Object.keys(store()?.entries ?? {}).length).toBeGreaterThan(300)
  })

  it('works from memory without IndexedDB', async () => {
    const { result } = mount(ACCOUNT, { indexedDB: null })
    await wait(100)
    expect(server.bodies).toHaveLength(1)
    press()
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(2201))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    await wait(2100)
    expect(server.bodies).toHaveLength(2)
  })

  it("uses the new account's records after an account change and never sends the old account's change", async () => {
    const { result, rerender } = await synced()
    press()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', doc(2301))
    act(() => result.current.changed(draw('p0', 'NSE:INFY')))
    rerender({ account: 'other' })
    await wait(2100)
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].mode).toBe('first_run')
    expect(server.bodies[0].writer).toBe(
      localStorage.getItem('oa-chart-sync:other:writer')!.replaceAll('"', '')
    )
    expect(server.bodies[0].writer).not.toBe(
      localStorage.getItem(`oa-chart-sync:${ACCOUNT}:writer`)!.replaceAll('"', '')
    )
    expect(store('other')).toBeDefined()
  })

  it('sends no API key and no Authorization header with any request', async () => {
    const { result } = await synced()
    press()
    page.workspace = () => workspaceAt('1h')
    act(() => result.current.changed({ page: 'workspace' }))
    await wait(2100)
    const calls = vi.mocked(fetch).mock.calls
    expect(calls.length).toBeGreaterThan(0)
    for (const [, init] of calls) {
      const headers = Object.keys((init?.headers as Record<string, string>) ?? {}).map((name) =>
        name.toLowerCase()
      )
      expect(headers).not.toContain('authorization')
      expect(headers).not.toContain('x-api-key')
      expect(String(init?.body ?? '')).not.toMatch(/apikey|api_key/i)
    }
  })
})

describe('making the server match this browser', () => {
  it('sends every entry with the key list of each pane', async () => {
    const { result } = await synced()
    await act(async () => {
      const done = result.current.mirror()
      await vi.advanceTimersByTimeAsync(100)
      await done
    })
    expect(server.bodies).toHaveLength(1)
    expect(server.bodies[0].mode).toBe('mirror')
    expect(server.bodies[0].present).toEqual({
      grid: { p0: ['NSE:INFY', 'NSE_INDEX:NIFTY'], p1: ['NSE:M%26M'] },
    })
    expect(keysOf(server.bodies[0])).toHaveLength(3)
  })
})

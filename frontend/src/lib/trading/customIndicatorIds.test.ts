/**
 * Which file registers each custom indicator id.
 *
 * A saved study list names `ema`, never whether that `ema` was the built-in or
 * a custom module registered over it. A device reading the chart setup gets
 * this map with it, so it can drop a study it would otherwise compute with the
 * wrong code. The page learns the map from the modules as they register; until
 * one has, the loader's stored manifest says what they registered last time.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const MANIFEST_KEY = 'openalgo.customIndicators.manifest.v1'

type Loader = typeof import('./customIndicators')

/** A fresh loader, with none of another test's modules registered. */
async function loader(): Promise<Loader> {
  vi.resetModules()
  return import('./customIndicators')
}

function descriptor(id: string) {
  return {
    id,
    name: `Custom ${id}`,
    placement: 'onchart',
    inputs: [],
    plots: [{ key: 'close', type: 'line' }],
    calc: (bars: { close: number }[]) => ({ close: bars.map((bar) => bar.close) }),
  }
}

/** A module at `/custom-indicators/<file>?v=<mtime>` registering `ids`. */
function serveModule(file: string, mtime: number, ids: string[]) {
  vi.doMock(`/custom-indicators/${file}?v=${mtime}`, () => ({
    default: ({ registerIndicator }: { registerIndicator(value: unknown): void }) => {
      for (const id of ids) registerIndicator(descriptor(id))
    },
  }))
}

function serveIndex(modules: { file: string; mtime: number }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true, json: async () => modules }) as unknown as Response)
  )
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('the custom indicator id map', () => {
  it('reads the stored manifest before any module has loaded', async () => {
    localStorage.setItem(
      MANIFEST_KEY,
      JSON.stringify({ 'bands.js@10': ['vwap_bands', 'ema'], 'feed.js@20': ['oi_feed'] })
    )
    const { customIndicatorIds } = await loader()
    expect(customIndicatorIds()).toEqual({
      vwap_bands: 'bands.js',
      ema: 'bands.js',
      oi_feed: 'feed.js',
    })
  })

  it('is empty with no manifest and nothing loaded', async () => {
    const { customIndicatorIds } = await loader()
    expect(customIndicatorIds()).toEqual({})
  })

  it("maps a loaded module's ids to its file, one that replaces a built-in included, and tells its listener once per module", async () => {
    // Stale: the same file at an older version, and a file the server no longer lists.
    localStorage.setItem(
      MANIFEST_KEY,
      JSON.stringify({ 'my_ema.js@1': ['old_id'], 'gone.js@3': ['gone'] })
    )
    serveModule('my_ema.js', 7, ['ema', 'ema_fast'])
    serveModule('bands.js', 8, ['vwap_bands'])
    serveIndex([
      { file: 'my_ema.js', mtime: 7 },
      { file: 'bands.js', mtime: 8 },
    ])
    const { customIndicatorIds, loadCustomIndicators, subscribeCustomIndicatorIds } = await loader()
    const heard = vi.fn()
    const stop = subscribeCustomIndicatorIds(heard)

    const load = await loadCustomIndicators()
    expect(load.errors).toEqual([])
    expect(heard).toHaveBeenCalledTimes(2)
    expect(customIndicatorIds()).toEqual({
      ema: 'my_ema.js',
      ema_fast: 'my_ema.js',
      vwap_bands: 'bands.js',
    })

    stop()
    await loadCustomIndicators()
    expect(heard).toHaveBeenCalledTimes(2)
  })

  it("keeps a listed module's stored ids while another one has loaded", async () => {
    localStorage.setItem(
      MANIFEST_KEY,
      JSON.stringify({ 'feed.js@20': ['oi_feed', 'ema'], 'bands.js@8': ['vwap_bands'] })
    )
    serveModule('bands.js', 8, ['vwap_bands'])
    serveIndex([
      { file: 'bands.js', mtime: 8 },
      { file: 'feed.js', mtime: 20 },
    ])
    const { customIndicatorIds, ensureCustomIndicators } = await loader()
    // Only the module a saved layout needs is loaded; the other one has not run
    // yet, and its override of `ema` must still be known.
    await ensureCustomIndicators(['vwap_bands'])
    expect(customIndicatorIds()).toEqual({
      oi_feed: 'feed.js',
      ema: 'feed.js',
      vwap_bands: 'bands.js',
    })
  })

  it('a listener that throws does not stop the next module from announcing', async () => {
    serveModule('a.js', 1, ['alpha'])
    serveModule('b.js', 1, ['beta'])
    serveIndex([
      { file: 'a.js', mtime: 1 },
      { file: 'b.js', mtime: 1 },
    ])
    const { loadCustomIndicators, subscribeCustomIndicatorIds } = await loader()
    const calm = vi.fn()
    subscribeCustomIndicatorIds(() => {
      throw new Error('reader failed')
    })
    subscribeCustomIndicatorIds(calm)
    const load = await loadCustomIndicators()
    expect(load.loaded).toEqual(['a.js', 'b.js'])
    expect(calm).toHaveBeenCalledTimes(2)
  })
})

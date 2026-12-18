/**
 * What a chart setup save costs the /trading main thread, outside `vitest run`
 * (`npx vitest bench --run src/lib/trading/chartSync.bench.ts`).
 *
 * The target is a frame: a save after one change must finish well inside
 * 16 ms with 3 MiB of drawings stored, because it runs on the thread that
 * draws the charts. A first run reads everything, but in idle chunks of at
 * most 8 ms, so its whole cost is recorded here only to size those chunks.
 * The deterministic guards (one parse and one fingerprint per change, sizes
 * exact, no quadratic split) live in `chartSync.test.ts`.
 */
import { bench, describe } from 'vitest'
import {
  buildChanges,
  type ChartSyncInput,
  type Dirty,
  entryKey,
  FingerprintCache,
  fingerprint,
  REQUEST_ENTRIES,
  REQUEST_LIMIT,
  type Settled,
  splitRequests,
} from './chartSync'

/** A little over 3 MiB of drawings: 88 documents of about 36 KiB over two panes. */
const texts = new Map<string, string>()
for (let index = 0; index < 88; index++)
  texts.set(
    entryKey('grid', index % 2 ? 'p1' : 'p0', `NSE:S${index}`),
    JSON.stringify({
      version: 2,
      drawings: Array.from({ length: 200 }, (_, n) => ({
        id: `d${index}-${n}`,
        tool: 'trendline',
        points: [
          { time: 1764300600 + n * 60, price: 26120 + n },
          { time: 1764318600 + n * 60, price: 26240 - n },
        ],
        style: { color: '#f23645', lineWidth: 2 },
        paneIndex: 0,
        zIndex: n,
      })),
    })
  )
const all = [...texts.values()].join('')
// The number this records is the one the design promises: a save with 3 MiB stored.
if (all.length < 3 * 1048576)
  throw new Error(
    `the benchmark stores ${all.length} bytes, under the 3 MiB it is meant to measure`
  )

const input: ChartSyncInput = {
  context: 'grid',
  workspace: () => {
    throw new Error('not dirty')
  },
  entry: (key) => texts.get(key) ?? null,
  timeframes: () => ({ version: 1, favorites: ['1m', '5m'], custom: [] }),
  customIds: () => ({}),
  deleteContexts: [],
}
const head = {
  mode: 'replace' as const,
  store_id: 'f',
  base_revision: 1,
  writer: 'w',
  library: '2.7.5',
}
const limits = { bytes: REQUEST_LIMIT, entries: REQUEST_ENTRIES }
const every: Dirty = {
  workspace: false,
  preferences: false,
  customIds: false,
  entries: new Set(texts.keys()),
}

const warm = new FingerprintCache()
const settled: Settled = { entries: {} }
for (const [key, text] of texts) settled.entries[key] = { fp: warm.get(key, text), state: 'taken' }
const changed = entryKey('grid', 'p1', 'NSE:S41')
const versions = [
  texts.get(changed)!,
  texts.get(changed)!.replace('"lineWidth":2', '"lineWidth":3'),
]
let edits = 0

describe(`chart setup save over ${(all.length / 1048576).toFixed(1)} MiB stored`, () => {
  bench('one change: build and split (target: well inside a 16 ms frame)', () => {
    // A real edit every time, so the entry is parsed and hashed every time.
    texts.set(changed, versions[edits++ % 2])
    const changes = buildChanges(
      input,
      { ...every, entries: new Set([changed]) },
      settled,
      warm,
      'replace'
    )
    splitRequests(changes, head, limits)
  })

  bench('fingerprint of everything stored (FNV-1a 64, 32-bit halves)', () => {
    fingerprint(all)
  })

  bench('first run: check, fingerprint and split every entry (spread over idle chunks)', () => {
    const changes = buildChanges(input, every, { entries: {} }, new FingerprintCache(), 'first_run')
    splitRequests(changes, { ...head, mode: 'first_run' }, limits)
  })
})

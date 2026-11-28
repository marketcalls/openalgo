/**
 * The chart setup the server keeps for devices, built from what /trading
 * already holds, touching only what changed.
 *
 * Two fixtures fix the PUT bodies the server and the web agree on
 * (`test/fixtures/chart_sync/`, produced by the library's own parsers); the
 * builder must produce them from the captures and stored texts that describe
 * them. The rest pins what the design reviews found: no view in the
 * workspace, the context decided by the storage on screen, entries checked as
 * the server checks them, a part sent only when it differs from this
 * browser's own settled copy, a cost bounded by what changed, and requests
 * small enough for the default proxy's 1 MiB body limit.
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { migrateDrawings } from 'openalgo-charts/draw'
import type { WorkspacePayload } from 'openalgo-charts/workspace'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  buildChanges,
  type ChartSyncChanges,
  type ChartSyncContext,
  type ChartSyncInput,
  type ChartSyncMode,
  chartSyncLibrary,
  checkEntry,
  type Dirty,
  DOCUMENT_LIMIT,
  entryKey,
  FingerprintCache,
  fingerprint,
  gridEntries,
  REQUEST_ENTRIES,
  REQUEST_LIMIT,
  type Settled,
  splitRequests,
  workspaceContext,
} from './chartSync'

const HERE = dirname(fileURLToPath(import.meta.url))
const fixture = (name: string) =>
  JSON.parse(readFileSync(resolve(HERE, '../../../../test/fixtures/chart_sync', name), 'utf-8'))
const FIRST_RUN = fixture('put_first_run.json')
const REPLACE = fixture('put_replace.json')
const WRITER = 'q2Jx0bE1n9wYxk3a'
const TIMEFRAMES = FIRST_RUN.preferences.timeframes
const WS = 'ws:0c4e7d21a9b3f655' as const
const utf8 = (text: string) => new TextEncoder().encode(text).length
const EMPTY_DOC = '{"version":2,"drawings":[]}'

afterEach(() => {
  vi.restoreAllMocks()
})

/** The fixture's workspace as a live capture holds it: with the view, drawings and alerts. */
function capture(): WorkspacePayload {
  const workspace = structuredClone(FIRST_RUN.workspace) as WorkspacePayload
  for (const pane of workspace.panes) {
    pane.chart = {
      ...pane.chart,
      viewport: { from: 120.5, to: 260 },
      barSpacing: 7.25,
      drawings: { version: 2, drawings: [] },
      alerts: { version: 1, alerts: [] },
    }
  }
  return workspace
}

/** Stored texts by entry key, from a body's drawings (nulls left out). */
function stored(drawings: Record<string, Record<string, Record<string, unknown>>>) {
  const texts = new Map<string, string>()
  for (const [context, panes] of Object.entries(drawings))
    for (const [pane, instruments] of Object.entries(panes))
      for (const [instrument, document] of Object.entries(instruments))
        if (document !== null)
          texts.set(
            entryKey(context as ChartSyncContext, pane, instrument),
            JSON.stringify(document)
          )
  return texts
}

function input(
  texts: Map<string, string> = stored(FIRST_RUN.drawings),
  extra: Partial<ChartSyncInput> = {}
): ChartSyncInput {
  return {
    context: 'grid',
    workspace: capture,
    entry: (key) => texts.get(key) ?? null,
    timeframes: () => TIMEFRAMES,
    customIds: () => ({}),
    deleteContexts: [],
    ...extra,
  }
}

const dirty = (parts: Partial<Dirty> = {}): Dirty => ({
  workspace: false,
  preferences: false,
  customIds: false,
  entries: new Set(),
  ...parts,
})
const everything = (texts: Map<string, string>): Dirty =>
  dirty({ workspace: true, preferences: true, customIds: true, entries: new Set(texts.keys()) })
const nothingSettled = (): Settled => ({ entries: {} })

const head = (mode: ChartSyncMode, store: string | null, revision: number | null) => ({
  mode,
  store_id: store,
  base_revision: revision,
  writer: WRITER,
  library: chartSyncLibrary(),
})

/** What a browser settles after the server answered every part of `changes`. */
function settle(changes: ChartSyncChanges, settled: Settled = nothingSettled()): Settled {
  const next: Settled = { ...settled, entries: { ...settled.entries } }
  if (changes.workspaceFp) next.workspace = changes.workspaceFp
  if (changes.preferencesFp) next.preferences = changes.preferencesFp
  if (changes.customIdsFp) next.customIds = changes.customIdsFp
  for (const entry of changes.entries)
    if (entry.fp) next.entries[entry.key] = { fp: entry.fp, state: 'taken' }
    else delete next.entries[entry.key]
  for (const skip of changes.skips)
    next.entries[skip.key] = { fp: skip.fp, state: 'skipped', reason: skip.reason }
  return next
}

/** The bodies' JSON as sent, for a first part with no store yet. */
function sent(changes: ChartSyncChanges, mode: ChartSyncMode = changes.mode) {
  return splitRequests(changes, head(mode, null, null), {
    bytes: REQUEST_LIMIT,
    entries: REQUEST_ENTRIES,
  }).map((part) => JSON.parse(part.json({ store_id: null, base_revision: null })))
}

describe('the workspace a device reads', () => {
  it("carries no view: no viewport, bar spacing or pinned price range, and no pane's drawings or alerts", () => {
    const pinned = capture()
    pinned.panes[0].chart = {
      ...pinned.panes[0].chart,
      panes: [
        {
          weight: 3,
          priceScale: {
            marginTop: 0.1,
            marginBottom: 0.1,
            minMove: 0.05,
            mode: 'linear',
            inverted: false,
            autoScale: false,
            range: { min: 26000, max: 26400 },
            ratioLock: { barSpacing: 7.25, height: 400 },
          },
        },
      ],
    }
    const changes = buildChanges(
      input(undefined, { workspace: () => pinned }),
      dirty({ workspace: true }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    const workspace = changes.workspace!
    for (const pane of workspace.panes) {
      expect(pane.chart).not.toHaveProperty('viewport')
      expect(pane.chart).not.toHaveProperty('barSpacing')
      expect(pane.chart).not.toHaveProperty('drawings')
      expect(pane.chart).not.toHaveProperty('alerts')
    }
    const scale = workspace.panes[0].chart.panes?.[0].priceScale
    expect(scale?.autoScale).toBe(true)
    expect(scale).not.toHaveProperty('range')
    expect(scale).not.toHaveProperty('ratioLock')
    // What the trader set up stays.
    expect(workspace.panes[0].chart.panes?.[0].weight).toBe(3)
    expect(workspace.panes[0].chart.indicators).toHaveLength(2)
  })

  it("equals the agreed first-run fixture's workspace for the same capture", () => {
    const changes = buildChanges(
      input(),
      dirty({ workspace: true }),
      nothingSettled(),
      new FingerprintCache(),
      'first_run'
    )
    expect(changes.workspace).toEqual(FIRST_RUN.workspace)
  })

  it('leaves out any setting the library holds private, such as a study input named token', () => {
    const workspace = capture()
    workspace.panes[0].chart.indicators![0].settings = { length: 20, token: 'abc123' }
    workspace.panes[0].settings = { 'canvas.grid.vertLines': false, apikey: 'k-123' }
    const changes = buildChanges(
      input(undefined, { workspace: () => workspace }),
      dirty({ workspace: true }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(changes.workspace!.panes[0].chart.indicators![0].settings).toEqual({ length: 20 })
    expect(changes.workspace!.panes[0].settings).toEqual({ 'canvas.grid.vertLines': false })
    expect(JSON.stringify(changes.workspace)).not.toMatch(/abc123|k-123/)
  })

  it('does not change the capture it was given', () => {
    const workspace = capture()
    const before = structuredClone(workspace)
    buildChanges(
      input(undefined, { workspace: () => workspace }),
      dirty({ workspace: true }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(workspace).toEqual(before)
  })

  it('is captured only when it is dirty', () => {
    const workspace = vi.fn(capture)
    buildChanges(
      input(undefined, { workspace }),
      dirty({ entries: new Set([entryKey('grid', 'p0', 'NSE:INFY')]) }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(workspace).not.toHaveBeenCalled()
  })

  it('stays dirty, and sends nothing for it, when it cannot be captured', () => {
    const changes = buildChanges(
      input(undefined, {
        workspace: () => {
          throw new Error('Chart history is loading')
        },
      }),
      dirty({ workspace: true }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(changes.workspaceFailed).toBe(true)
    expect(changes.workspace).toBeNull()
    expect(changes.empty).toBe(true)
  })
})

describe('the context on screen', () => {
  it('follows the storage the terminals on screen use, not the active id alone', () => {
    // Save As from the preset grid: the id is set, the panes still write localStorage.
    expect(workspaceContext(false, 'W')).toBe('grid')
    expect(workspaceContext(false, null)).toBe('grid')
    expect(workspaceContext(true, 'W')).toBe(`ws:${fingerprint('W')}`)
    expect(workspaceContext(true, 'W')).toMatch(/^ws:[0-9a-f]{16}$/)
    expect(workspaceContext(true, 'a')).not.toBe(workspaceContext(true, 'b'))
    // A prepared grid whose named workspace was removed.
    expect(workspaceContext(true, null)).toBe('draft')
  })

  it('is part of the workspace fingerprint: a context change alone is a change, a selection change alone is not', () => {
    const cache = new FingerprintCache()
    const first = buildChanges(
      input(),
      dirty({ workspace: true }),
      nothingSettled(),
      cache,
      'replace'
    )
    const settled = settle(first)
    const selected = capture()
    selected.activePaneId = 'p1'
    const onlySelection = buildChanges(
      input(undefined, { workspace: () => selected }),
      dirty({ workspace: true }),
      settled,
      cache,
      'replace'
    )
    expect(onlySelection.workspace).toBeNull()
    expect(onlySelection.empty).toBe(true)

    const moved = buildChanges(
      input(undefined, { context: WS }),
      dirty({ workspace: true }),
      settled,
      cache,
      'replace'
    )
    expect(moved.workspace).not.toBeNull()
    expect(moved.workspaceFp).not.toBe(first.workspaceFp)
    expect(sent(moved)[0]).toMatchObject({ workspace_context: WS })
  })

  it('sends nothing for a chart whose view alone moved', () => {
    const cache = new FingerprintCache()
    const settled = settle(
      buildChanges(input(), dirty({ workspace: true }), nothingSettled(), cache, 'replace')
    )
    const panned = capture()
    panned.panes[0].chart.viewport = { from: 1, to: 2 }
    panned.panes[0].chart.barSpacing = 22
    const result = buildChanges(
      input(undefined, { workspace: () => panned }),
      dirty({ workspace: true }),
      settled,
      cache,
      'replace'
    )
    expect(result.empty).toBe(true)
  })
})

describe('the grid entries of localStorage', () => {
  it('lists the drawings entries of every preset pane, and neither the unscoped entry nor its marker', () => {
    localStorage.clear()
    localStorage.setItem('oa-trading-p0-draw:NSE:INFY', EMPTY_DOC)
    localStorage.setItem('oa-trading-p1-draw:NSE%3AX:Y', EMPTY_DOC)
    localStorage.setItem('oa-trading-p0-draw', EMPTY_DOC)
    localStorage.setItem('oa-trading-p0-draw-scoped', '1')
    localStorage.setItem('oa-trading-p0-symbol', '{"symbol":"INFY","exchange":"NSE"}')
    localStorage.setItem('oa-trading:fixture-draw:NSE:INFY', EMPTY_DOC)
    expect(gridEntries(localStorage)).toEqual([
      { context: 'grid', pane: 'p0', instrument: 'NSE:INFY', text: EMPTY_DOC },
      { context: 'grid', pane: 'p1', instrument: 'NSE%3AX:Y', text: EMPTY_DOC },
    ])
    localStorage.clear()
  })

  it('lets storage that cannot be read fail the scan rather than look empty', () => {
    const storage = {
      length: 1,
      key: () => {
        throw new DOMException('blocked', 'SecurityError')
      },
      getItem: () => null,
    }
    expect(() => gridEntries(storage)).toThrow()
  })
})

describe('every entry is checked with the server rules before it is sent', () => {
  const entry = (text: string, instrument = 'NSE:INFY', pane = 'p0') => ({
    context: 'grid' as const,
    pane,
    instrument,
    text,
  })

  it('migrates a 1.9.x array to a version 2 document', () => {
    const legacy = JSON.stringify([
      {
        id: 'old1',
        tool: 'text',
        paneIndex: 0,
        points: [{ time: 1780000000, price: 1380 }],
        style: { color: '#e4e8f4', text: 'Supply zone', fontSize: 14 },
      },
    ])
    const checked = checkEntry(entry(legacy), migrateDrawings)
    expect(checked.ok).toBe(true)
    if (!checked.ok) return
    expect(checked.document.version).toBe(2)
    expect(checked.document.drawings[0]).toMatchObject({
      id: 'old1',
      tool: 'text',
      text: { value: 'Supply zone' },
    })
    expect(checked.bytes).toBe(utf8(JSON.stringify(checked.document)))
  })

  it('waits for the migration when the drawing tier is not loaded, rather than refusing the entry', () => {
    expect(checkEntry(entry('[]'))).toEqual({ ok: false, reason: 'legacy' })
  })

  it('refuses broken JSON, a version 4 document, an instrument key with a space and a 600 KiB entry, each with its reason', () => {
    const huge = JSON.stringify({
      version: 2,
      drawings: [{ id: 'd1', tool: 'text', points: [], style: { note: 'x'.repeat(600 * 1024) } }],
    })
    expect(checkEntry(entry('{"version":2,"drawings":['))).toEqual({
      ok: false,
      reason: 'invalid',
    })
    expect(checkEntry(entry('{"version":4,"drawings":[]}'))).toEqual({
      ok: false,
      reason: 'unsupported_version',
    })
    expect(checkEntry(entry(EMPTY_DOC, 'NSE:has space'))).toEqual({ ok: false, reason: 'invalid' })
    expect(checkEntry(entry(huge))).toEqual({ ok: false, reason: 'too_large' })
  })

  it('refuses what the server would: a bad pane, a key with two colons or too long, the wrong shape, too deep', () => {
    let deep: unknown = 1
    for (let level = 0; level < 64; level++) deep = [deep]
    for (const bad of [
      entry(EMPTY_DOC, 'NSE:INFY', 'bad pane'),
      entry(EMPTY_DOC, 'NSE:A:B'),
      entry(EMPTY_DOC, `NSE:${'x'.repeat(101)}`),
      entry('"text"'),
      entry('{"version":2}'),
      entry('{"version":"2","drawings":[]}'),
      entry(JSON.stringify({ version: 2, drawings: [deep] })),
    ])
      expect(checkEntry(bad)).toEqual({ ok: false, reason: 'invalid' })
  })

  it('takes a document at the depth limit, a version 3 one, and an empty one', () => {
    // The document is level 1, its list level 2: 62 more nested lists reach 64.
    let deep: unknown = []
    for (let level = 0; level < 61; level++) deep = [deep]
    expect(checkEntry(entry(JSON.stringify({ version: 2, drawings: [deep] }))).ok).toBe(true)
    // One level more puts a non-empty container at the limit.
    expect(checkEntry(entry(JSON.stringify({ version: 2, drawings: [[deep]] })))).toEqual({
      ok: false,
      reason: 'invalid',
    })
    expect(checkEntry(entry('{"version":3,"drawings":[],"groups":[]}')).ok).toBe(true)
    expect(checkEntry(entry(EMPTY_DOC)).ok).toBe(true)
  })

  it('measures a document as the server stores it, with every non-ASCII character escaped', () => {
    // 100,000 three-byte characters: 300,000 bytes of UTF-8, 600,000 escaped.
    const wide = JSON.stringify({
      version: 2,
      drawings: [{ id: 'd1', tool: 'text', points: [], text: { value: '€'.repeat(100_000) } }],
    })
    expect(utf8(wide)).toBeLessThan(DOCUMENT_LIMIT)
    expect(checkEntry(entry(wide))).toEqual({ ok: false, reason: 'too_large' })
  })

  it('never sends an entry that fails, and records it as a local skip with its fingerprint', () => {
    const texts = new Map([[entryKey('grid', 'p0', 'NSE:SBIN'), '{"version":9,"drawings":[]}']])
    const changes = buildChanges(
      input(texts),
      dirty({ entries: new Set(texts.keys()) }),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(changes.entries).toEqual([])
    expect(changes.skips).toEqual([
      {
        key: entryKey('grid', 'p0', 'NSE:SBIN'),
        fp: fingerprint('{"version":9,"drawings":[]}'),
        reason: 'unsupported_version',
      },
    ])
    expect(changes.empty).toBe(true)
    // Recorded, it is not looked at again until its text changes.
    const again = buildChanges(
      input(texts),
      dirty({ entries: new Set(texts.keys()) }),
      settle(changes),
      new FingerprintCache(),
      'replace'
    )
    expect(again.skips).toEqual([])
    expect(again.empty).toBe(true)
  })
})

describe('only what changed in this browser is sent', () => {
  function firstRun() {
    const texts = stored(FIRST_RUN.drawings)
    const cache = new FingerprintCache()
    const changes = buildChanges(
      input(texts),
      everything(texts),
      nothingSettled(),
      cache,
      'first_run'
    )
    return { texts, cache, settled: settle(changes) }
  }

  it('sends nothing with the settled copy up to date', () => {
    const { texts, cache, settled } = firstRun()
    const changes = buildChanges(input(texts), everything(texts), settled, cache, 'replace')
    expect(changes.empty).toBe(true)
    expect(
      splitRequests(changes, head('replace', 'f', 1), {
        bytes: REQUEST_LIMIT,
        entries: REQUEST_ENTRIES,
      })
    ).toEqual([])
  })

  it('sends only the one dirty entry that changed', () => {
    const { texts, cache, settled } = firstRun()
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    texts.set(infy, '{"version":2,"drawings":[],"groups":[]}')
    const changes = buildChanges(
      input(texts),
      dirty({ entries: new Set([infy]) }),
      settled,
      cache,
      'replace'
    )
    expect(changes.workspace).toBeNull()
    expect(changes.preferences).toBeNull()
    expect(changes.entries.map((entry) => [entry.key, entry.document])).toEqual([
      [infy, { version: 2, drawings: [], groups: [] }],
    ])
  })

  it('reads no entry that no signal marked, however it changed', () => {
    const { texts, cache, settled } = firstRun()
    texts.set(entryKey('grid', 'p1', 'NSE:M%26M'), '{"version":2,"drawings":[],"groups":[]}')
    const entry = vi.fn((key: string) => texts.get(key) ?? null)
    const changes = buildChanges(
      input(texts, { entry }),
      dirty({ workspace: true }),
      settled,
      cache,
      'replace'
    )
    expect(entry).not.toHaveBeenCalled()
    expect(changes.empty).toBe(true)
  })

  it('does not send a dirty entry equal to its settled fingerprint, such as one a first run kept', () => {
    const texts = new Map([[entryKey('grid', 'p0', 'NSE_INDEX:NIFTY'), EMPTY_DOC]])
    const kept: Settled = {
      entries: {
        [entryKey('grid', 'p0', 'NSE_INDEX:NIFTY')]: { fp: fingerprint(EMPTY_DOC), state: 'kept' },
      },
    }
    const changes = buildChanges(
      input(texts),
      dirty({ entries: new Set(texts.keys()) }),
      kept,
      new FingerprintCache(),
      'replace'
    )
    expect(changes.empty).toBe(true)
  })

  it('sends a null for a settled entry no longer stored, and only for one the server took from it', () => {
    const { texts, cache, settled } = firstRun()
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    const nifty = entryKey('grid', 'p0', 'NSE_INDEX:NIFTY')
    texts.delete(infy)
    texts.delete(nifty)
    settled.entries[nifty] = { ...settled.entries[nifty], state: 'kept' }
    const changes = buildChanges(
      input(texts),
      dirty({ entries: new Set([infy, nifty]) }),
      settled,
      cache,
      'replace'
    )
    expect(changes.entries).toEqual([
      expect.objectContaining({ key: infy, document: null, fp: null }),
    ])
    // Another browser's copy the server kept is left alone; this browser
    // simply forgets it.
    expect(changes.forget).toEqual([nifty])
  })

  it('leaves an entry it cannot read now dirty, and never deletes the copy the server has', () => {
    const tcs = entryKey(WS, 'p1', 'NSE:TCS')
    const changes = buildChanges(
      input(new Map(), { context: WS, entry: () => undefined }),
      dirty({ entries: new Set([tcs]) }),
      { entries: { [tcs]: { fp: 'aaaa', state: 'taken' } } },
      new FingerprintCache(),
      'replace'
    )
    expect(changes.entries).toEqual([])
    expect(changes.forget).toEqual([])
    expect(changes.unreadable).toEqual([tcs])
    expect(changes.empty).toBe(true)
  })

  it('sends no null in a first run: the server keeps what it holds', () => {
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    const changes = buildChanges(
      input(new Map()),
      dirty({ workspace: true, entries: new Set([infy]) }),
      { entries: { [infy]: { fp: 'aaaa', state: 'taken' } } },
      new FingerprintCache(),
      'first_run'
    )
    expect(changes.entries).toEqual([])
    expect(changes.workspace).not.toBeNull()
  })

  it('sends the custom id map, an id replacing a built-in included, only when it differs', () => {
    const ids = { vwap_bands: 'vwap_bands.js', ema: 'my_ema.js', 'bad id': 'x.js', ok: '../up.js' }
    const cache = new FingerprintCache()
    const first = buildChanges(
      input(new Map(), { customIds: () => ids }),
      dirty({ customIds: true }),
      nothingSettled(),
      cache,
      'replace'
    )
    expect(first.customIds).toEqual({ vwap_bands: 'vwap_bands.js', ema: 'my_ema.js' })
    expect(sent(first)[0].custom_ids).toEqual({ vwap_bands: 'vwap_bands.js', ema: 'my_ema.js' })
    const again = buildChanges(
      input(new Map(), { customIds: () => ids }),
      dirty({ customIds: true }),
      settle(first),
      cache,
      'replace'
    )
    expect(again.customIds).toBeNull()
    expect(again.empty).toBe(true)
  })

  it('sends the preferences when the interval favourites changed', () => {
    const cache = new FingerprintCache()
    const settled = settle(
      buildChanges(input(), dirty({ preferences: true }), nothingSettled(), cache, 'replace')
    )
    const changes = buildChanges(
      input(undefined, {
        timeframes: () => ({ version: 1, favorites: ['1m', '5m', '1h'], custom: ['7m'] }),
      }),
      dirty({ preferences: true }),
      settled,
      cache,
      'replace'
    )
    expect(changes.preferences).toEqual({
      timeframes: { version: 1, favorites: ['1m', '5m', '1h'], custom: ['7m'] },
    })
  })

  it('carries acked_at after a replacement only for entries still as the old store took them', () => {
    const { texts, cache, settled } = firstRun()
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    const nifty = entryKey('grid', 'p0', 'NSE_INDEX:NIFTY')
    const mm = entryKey('grid', 'p1', 'NSE:M%26M')
    settled.entries[infy] = { ...settled.entries[infy], at: '2026-11-20T04:01:13Z' }
    settled.entries[nifty] = {
      ...settled.entries[nifty],
      state: 'kept',
      at: '2026-11-21T00:00:00Z',
    }
    settled.entries[mm] = { ...settled.entries[mm], at: '2026-11-22T00:00:00Z' }
    texts.set(mm, '{"version":2,"drawings":[],"groups":[]}')
    const changes = buildChanges(input(texts), everything(texts), settled, cache, 'first_run', {
      replaced: true,
    })
    const body = sent(changes)[0]
    expect(body.acked_at).toEqual({ grid: { p0: { 'NSE:INFY': '2026-11-20T04:01:13Z' } } })
  })

  it('never deletes the context on screen, nor names a context the server would refuse', () => {
    const changes = buildChanges(
      input(new Map(), {
        context: WS,
        deleteContexts: [WS, 'ws:5b1d00e7c2aa9f13', 'ws:nothex', 'grid', 'draft'],
      }),
      dirty(),
      nothingSettled(),
      new FingerprintCache(),
      'replace'
    )
    expect(changes.deleteContexts).toEqual(['ws:5b1d00e7c2aa9f13'])
    expect(changes.empty).toBe(false)
  })

  it('reproduces the agreed replace fixture', () => {
    const texts = stored(REPLACE.drawings)
    const infy = entryKey('grid', 'p0', 'NSE:INFY')
    const sbin = entryKey('grid', 'p0', 'NSE:SBIN')
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    const settled: Settled = {
      entries: {
        [infy]: { fp: fingerprint(EMPTY_DOC), state: 'taken' },
        [sbin]: { fp: fingerprint(EMPTY_DOC), state: 'taken' },
      },
    }
    const changes = buildChanges(
      input(texts, { context: WS, deleteContexts: ['ws:5b1d00e7c2aa9f13'] }),
      dirty({ entries: new Set([infy, sbin, tcs]) }),
      settled,
      new FingerprintCache(),
      'replace'
    )
    const parts = splitRequests(changes, head('replace', '7f3a9c01b2d4e6f8', 41), {
      bytes: REQUEST_LIMIT,
      entries: REQUEST_ENTRIES,
    })
    expect(
      parts.map((part) =>
        JSON.parse(part.json({ store_id: '7f3a9c01b2d4e6f8', base_revision: 41 }))
      )
    ).toEqual([REPLACE])
  })
})

describe('the first-run body', () => {
  it('is the agreed fixture for a first open of this browser', () => {
    const texts = stored(FIRST_RUN.drawings)
    const changes = buildChanges(
      input(texts),
      everything(texts),
      nothingSettled(),
      new FingerprintCache(),
      'first_run'
    )
    expect(sent(changes)).toEqual([FIRST_RUN])
  })
})

describe('making the server match this browser', () => {
  it('sends every entry with the complete key list of each pane, never split', () => {
    const grid = entryKey('grid', 'p0', 'NSE:INFY')
    const tcs = entryKey(WS, 'p0', 'NSE:TCS')
    const texts = new Map([
      [grid, EMPTY_DOC],
      [tcs, EMPTY_DOC],
    ])
    const present = [
      { context: 'grid' as const, pane: 'p0', instruments: ['NSE:INFY'] },
      { context: 'grid' as const, pane: 'p1', instruments: [] },
      { context: WS, pane: 'p0', instruments: ['NSE:TCS'] },
    ]
    const cache = new FingerprintCache()
    const settled = settle(
      buildChanges(input(texts), everything(texts), nothingSettled(), cache, 'first_run')
    )
    const changes = buildChanges(
      input(texts, { context: WS, present }),
      everything(texts),
      settled,
      cache,
      'mirror'
    )
    expect(changes.workspace).not.toBeNull()
    expect(changes.entries.map((entry) => entry.key).sort()).toEqual([grid, tcs].sort())
    const body = sent(changes)[0]
    expect(body.present).toEqual({ grid: { p0: ['NSE:INFY'], p1: [] }, [WS]: { p0: ['NSE:TCS'] } })
  })
})

describe('the cost of a save is bounded by what changed', () => {
  /** About 3 MiB of drawings over two panes, in documents of about 40 KiB. */
  function heavy(count = 80, size = 40 * 1024) {
    const texts = new Map<string, string>()
    for (let index = 0; index < count; index++)
      texts.set(
        entryKey('grid', index % 2 ? 'p1' : 'p0', `NSE:S${index}`),
        JSON.stringify({
          version: 2,
          drawings: [
            { id: `d${index}`, tool: 'text', points: [], style: { note: 'y'.repeat(size) } },
          ],
        })
      )
    return texts
  }

  it('with 3 MiB stored and one entry changed, parses one entry and computes one fingerprint', () => {
    const texts = heavy()
    expect([...texts.values()].reduce((sum, text) => sum + text.length, 0)).toBeGreaterThan(
      3 * 1024 * 1024
    )
    const warm = new FingerprintCache()
    const settled = settle(
      buildChanges(input(texts), everything(texts), nothingSettled(), warm, 'first_run')
    )
    const changedKey = entryKey('grid', 'p1', 'NSE:S41')
    texts.set(changedKey, '{"version":2,"drawings":[],"groups":[]}')

    const hash = vi.fn(fingerprint)
    const cache = new FingerprintCache(hash)
    const parse = vi.spyOn(JSON, 'parse')
    const started = performance.now()
    const changes = buildChanges(
      input(texts),
      dirty({ entries: new Set([changedKey]) }),
      settled,
      cache,
      'replace'
    )
    const parts = splitRequests(changes, head('replace', 'f', 3), {
      bytes: REQUEST_LIMIT,
      entries: REQUEST_ENTRIES,
    })
    const elapsed = performance.now() - started
    expect(parse).toHaveBeenCalledTimes(1)
    expect(hash).toHaveBeenCalledTimes(1)
    expect(parts).toHaveLength(1)
    expect(elapsed).toBeLessThan(100)
  })

  it('does not hash a text it has already hashed for that key', () => {
    const hash = vi.fn(fingerprint)
    const cache = new FingerprintCache(hash)
    const text = 'x'.repeat(1000)
    expect(cache.get('grid|p0|NSE:A', text)).toBe(fingerprint(text))
    expect(cache.get('grid|p0|NSE:A', text)).toBe(fingerprint(text))
    expect(hash).toHaveBeenCalledTimes(1)
    cache.get('grid|p0|NSE:A', `${text}y`)
    expect(hash).toHaveBeenCalledTimes(2)
  })

  it('cuts 3 MiB into bodies of at most 768 KiB, the workspace first, every entry once, one serialisation each', () => {
    const texts = heavy()
    const changes = buildChanges(
      input(texts),
      everything(texts),
      nothingSettled(),
      new FingerprintCache(),
      'first_run'
    )
    const stringify = vi.spyOn(JSON, 'stringify')
    const parts = splitRequests(changes, head('first_run', null, null), {
      bytes: REQUEST_LIMIT,
      entries: REQUEST_ENTRIES,
    })
    expect(stringify).toHaveBeenCalledTimes(parts.length)
    stringify.mockRestore()
    expect(parts.length).toBeGreaterThanOrEqual(4)
    const bodies = parts.map((part) => {
      // Chained on the largest store id and revision a reply can give.
      const text = part.json({ store_id: '7f3a9c01b2d4e6f8', base_revision: 2 ** 53 - 1 })
      expect(utf8(text)).toBeLessThanOrEqual(REQUEST_LIMIT)
      // Sized exactly, without serialising anything but the body itself.
      expect(part.bytes).toBe(utf8(text))
      return JSON.parse(text)
    })
    expect(bodies[0].workspace).toBeDefined()
    expect(bodies[0].preferences).toBeDefined()
    expect(bodies.slice(1).every((body) => body.workspace === undefined)).toBe(true)
    const seen = bodies.flatMap((body) =>
      Object.entries(body.drawings ?? {}).flatMap(([context, panes]) =>
        Object.entries(panes as Record<string, object>).flatMap(([pane, instruments]) =>
          Object.keys(instruments).map((instrument) =>
            entryKey(context as ChartSyncContext, pane, instrument)
          )
        )
      )
    )
    expect(seen.sort()).toEqual([...texts.keys()].sort())
  })

  it('keeps every body at or under 1,000 entries', () => {
    const texts = heavy(2500, 10)
    const changes = buildChanges(
      input(texts),
      everything(texts),
      nothingSettled(),
      new FingerprintCache(),
      'first_run'
    )
    const parts = splitRequests(changes, head('first_run', null, null), {
      bytes: REQUEST_LIMIT,
      entries: REQUEST_ENTRIES,
    })
    expect(parts.length).toBe(3)
    expect(parts.map((part) => part.entries)).toEqual([1000, 1000, 500])
  })

  it('cuts smaller when asked, and gives an entry larger than the target a request of its own', () => {
    const texts = heavy()
    const changes = buildChanges(
      input(texts),
      everything(texts),
      nothingSettled(),
      new FingerprintCache(),
      'first_run'
    )
    const small = splitRequests(changes, head('first_run', null, null), {
      bytes: 192 * 1024,
      entries: 250,
    })
    expect(small.every((part) => part.bytes <= 192 * 1024)).toBe(true)
    const single = splitRequests(changes, head('first_run', null, null), { bytes: 0, entries: 1 })
    expect(single.length).toBe(changes.entries.length + 1)
  })

  it('has no BigInt anywhere in the builder', () => {
    const source = readFileSync(resolve(HERE, 'chartSync.ts'), 'utf-8')
    expect(source).not.toMatch(/BigInt|\d+n\b/)
  })
})

describe('names and fingerprints', () => {
  it('is FNV-1a 64 over UTF-8, sixteen hex characters', () => {
    expect(fingerprint('')).toBe('cbf29ce484222325')
    expect(fingerprint('a')).toBe('af63dc4c8601ec8c')
    expect(fingerprint('foobar')).toBe('85944171f73967e8')
    // Multi-byte and astral characters hash their UTF-8 bytes; a lone
    // surrogate hashes as the replacement character, as TextEncoder writes it.
    expect(fingerprint('€')).toBe('5646581b8855166b')
    expect(fingerprint('\u{1f600}')).toBe(fingerprint(String.fromCodePoint(0x1f600)))
    expect(fingerprint('a\ud83d')).toBe(fingerprint('a�'))
  })

  it('records the installed library version', () => {
    const pkg = JSON.parse(readFileSync(resolve(HERE, '../../../package.json'), 'utf-8'))
    expect(chartSyncLibrary()).toBe(pkg.dependencies['openalgo-charts'])
  })
})

describe('request sizes are exact', () => {
  it('sizes every part of a mixed save as it serialises: nulls, acked times, present lists, non-ASCII', () => {
    const texts = new Map<string, string>()
    for (let index = 0; index < 30; index++)
      texts.set(
        entryKey(index % 3 ? 'grid' : WS, `p${index % 4}`, `NSE:S${index}`),
        JSON.stringify({
          version: 2,
          drawings: [
            { id: `d${index}`, tool: 'text', points: [], text: { value: `€\ud83d x${index}` } },
          ],
        })
      )
    const gone = entryKey('grid', 'p0', 'NSE:GONE')
    const settled: Settled = { entries: { [gone]: { fp: 'f', state: 'taken' } } }
    for (const key of texts.keys())
      settled.entries[key] = { fp: fingerprint(texts.get(key)!), state: 'taken', at: 'T' }
    for (const mode of ['replace', 'first_run', 'mirror'] as const) {
      const changes = buildChanges(
        input(texts, {
          context: WS,
          customIds: () => ({ ema: 'my_ema.js' }),
          deleteContexts: ['ws:5b1d00e7c2aa9f13', 'ws:1111111111111111'],
          present: [
            { context: WS, pane: 'p0', instruments: ['NSE:S0', 'NSE:S12'] },
            { context: 'grid', pane: 'p1', instruments: [] },
          ],
        }),
        everything(new Map([...texts, [gone, '']])),
        mode === 'replace' ? { entries: { [gone]: settled.entries[gone] } } : settled,
        new FingerprintCache(),
        mode,
        { replaced: true }
      )
      for (const limit of [REQUEST_LIMIT, 2048, 600]) {
        const parts = splitRequests(changes, head(mode, null, null), { bytes: limit, entries: 7 })
        for (const part of parts) {
          const text = part.json({
            store_id: 'ffffffffffffffff',
            base_revision: Number.MAX_SAFE_INTEGER,
          })
          expect(part.bytes).toBe(utf8(text))
          expect(part.entries).toBeLessThanOrEqual(7)
          if (part.entries > 1) expect(part.bytes).toBeLessThanOrEqual(limit)
        }
      }
    }
  })
})

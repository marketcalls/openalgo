/**
 * The chart setup the server keeps for devices, built from what /trading
 * already holds. Pure: no network, no timers, nothing that can block or
 * change a chart (docs/prd/chart-sync.md, "Web write path").
 *
 * - The workspace is the grid on screen as the library's `WorkspacePayload`,
 *   each pane's chart through `stripView` (no viewport, bar spacing or pinned
 *   price range: a device opens on its own history and screen), its drawings
 *   and alerts removed, and the library's own parser over the result, which
 *   also drops every private field name (`apikey`, `token`, `armed`...).
 * - Drawings come from storage, never from a capture, keyed by the store they
 *   were kept in (the context), the pane and the library's instrument key.
 *   Each one is checked with the server's own rules before it is sent.
 * - Only what a change marked dirty is read, and a part is sent only when its
 *   fingerprint (FNV-1a 64) differs from the one this browser settled for it,
 *   so nothing differing means no request, and a stale browser never sends a
 *   copy it did not change.
 * - Requests are cut to fit the default proxy's 1 MiB body limit and the
 *   server's 1,000 entries, each body serialised once.
 */
import { VERSION } from 'openalgo-charts'
import type { DrawingsDocument } from 'openalgo-charts/draw'
import { stripView, type WidgetChartState } from 'openalgo-charts/widget'
import { parseWorkspacePayload, type WorkspacePayload } from 'openalgo-charts/workspace'

/** The store a drawings document came from: the preset grid, a named workspace, or a draft grid. */
export type ChartSyncContext = 'grid' | 'draft' | `ws:${string}`
export type ChartSyncMode = 'replace' | 'first_run' | 'mirror'
/** `${context}|${pane}|${instrument}`: none of the three can hold a `|`. */
export type EntryKey = string
/** Why the server, or this browser in its place, does not keep an entry. */
export type SkipReason = 'too_large' | 'invalid' | 'unsupported_version' | 'over_budget'

/** The most this browser puts in one request: under the default proxy's 1 MiB. */
export const REQUEST_LIMIT = 768 * 1024
/** The most drawings entries (documents and nulls) the server takes in one request. */
export const REQUEST_ENTRIES = 1000
/** Where halving the request targets after a refusal stops. */
export const REQUEST_FLOOR = 192 * 1024
export const ENTRIES_FLOOR = 250
/** One drawings document, as the server stores it. */
export const DOCUMENT_LIMIT = 512 * 1024
/** The workspace, as the server stores it. */
export const WORKSPACE_LIMIT = 512 * 1024
export const PREFERENCES_LIMIT = 64 * 1024
export const CUSTOM_IDS_LIMIT = 512
/** Containers nest at most this deep in one part, the part itself being level 1. */
export const DEPTH_LIMIT = 64

/**
 * The versions the server accepts, pinned to `test/fixtures/chart_sync/versions.json`
 * and to the installed library by `chartSync.versions.test.ts`.
 */
export const ACCEPTED_VERSIONS = {
  envelope: [1],
  chart_state: [1, 2],
  drawings: [2, 3],
  timeframes: [1],
} as const

const CONTEXT = /^(grid|draft|ws:[0-9a-f]{16})$/
const PANE = /^[A-Za-z0-9_-]{1,32}$/
/** The library's instrument key, as the server reads it: URI-encoded parts, at most one colon. */
const INSTRUMENT = /^(?:[A-Za-z0-9\-_.!~*'()%]{1,100}:)?[A-Za-z0-9\-_.!~*'()%]{1,100}$/
const INSTRUMENT_MAX = 200
const CUSTOM_ID = /^[A-Za-z0-9_.:-]{1,128}$/
const CUSTOM_FILE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.js$/
/** A preset pane's drawings entry in localStorage. */
const GRID_ENTRY = /^oa-trading-(p\d{1,2})-draw:(.+)$/

/** The installed openalgo-charts, recorded with every save. */
export function chartSyncLibrary(): string {
  return VERSION
}

/* ── FNV-1a 64, sizes ────────────────────────────────────────────────── */

/**
 * FNV-1a 64 of the text's UTF-8 bytes, as 16 hex characters, in 32-bit
 * arithmetic (arbitrary-precision integers cost about eight times as much):
 * the hash is two 32-bit halves, and the prime 2^40 + 0x1b3 multiplies as the
 * low half times 0x1b3 (taken in 16-bit pieces, so its carry into the high
 * half is exact) plus the low half shifted 8 into the high half. A lone
 * surrogate is hashed as U+FFFD, as `TextEncoder` writes it. The bytes are
 * produced on the fly, never allocated.
 */
export function fingerprint(text: string): string {
  let hi = 0xcbf29ce4 | 0
  let lo = 0x84222325 | 0
  for (let index = 0; index < text.length; index++) {
    let code = text.charCodeAt(index)
    if (code < 0x80) {
      const x = lo ^ code
      const low = (x & 0xffff) * 0x1b3
      const high = (x >>> 16) * 0x1b3 + (low >>> 16)
      lo = (high << 16) | (low & 0xffff)
      hi = (Math.imul(hi, 0x1b3) + (high >>> 16) + (x << 8)) | 0
      continue
    }
    // Two to four bytes, most significant first.
    let bytes: number
    let count: number
    if (code < 0x800) {
      bytes = ((0xc0 | (code >> 6)) << 8) | (0x80 | (code & 0x3f))
      count = 2
    } else {
      if (code >= 0xd800 && code <= 0xdfff) {
        const next = index + 1 < text.length ? text.charCodeAt(index + 1) : 0
        if (code <= 0xdbff && next >= 0xdc00 && next <= 0xdfff) {
          code = 0x10000 + ((code - 0xd800) << 10) + (next - 0xdc00)
          index++
        } else code = 0xfffd
      }
      if (code < 0x10000) {
        bytes =
          ((0xe0 | (code >> 12)) << 16) |
          ((0x80 | ((code >> 6) & 0x3f)) << 8) |
          (0x80 | (code & 0x3f))
        count = 3
      } else {
        bytes =
          ((0xf0 | (code >> 18)) << 24) |
          ((0x80 | ((code >> 12) & 0x3f)) << 16) |
          ((0x80 | ((code >> 6) & 0x3f)) << 8) |
          (0x80 | (code & 0x3f))
        count = 4
      }
    }
    for (let shift = (count - 1) * 8; shift >= 0; shift -= 8) {
      const x = lo ^ ((bytes >>> shift) & 0xff)
      const low = (x & 0xffff) * 0x1b3
      const high = (x >>> 16) * 0x1b3 + (low >>> 16)
      lo = (high << 16) | (low & 0xffff)
      hi = (Math.imul(hi, 0x1b3) + (high >>> 16) + (x << 8)) | 0
    }
  }
  return (hi >>> 0).toString(16).padStart(8, '0') + (lo >>> 0).toString(16).padStart(8, '0')
}

/** UTF-8 length of a string, without building the bytes (a lone surrogate counts 3). */
export function utf8Length(text: string): number {
  let bytes = 0
  for (let index = 0; index < text.length; index++) {
    const code = text.charCodeAt(index)
    if (code < 0x80) bytes += 1
    else if (code < 0x800) bytes += 2
    else if (code >= 0xd800 && code <= 0xdbff && index + 1 < text.length) {
      const next = text.charCodeAt(index + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        bytes += 4
        index++
      } else bytes += 3
    } else bytes += 3
  }
  return bytes
}

/**
 * Length of `JSON.stringify` output as the server stores it, every character
 * outside printable ASCII escaped as `\uXXXX`. `JSON.stringify` has already
 * escaped the control characters into ASCII, so what remains is a count.
 */
function storedLength(json: string): number {
  let length = json.length
  for (let index = 0; index < json.length; index++) {
    const code = json.charCodeAt(index)
    if (code > 0x7e) length += 5
  }
  return length
}

/** UTF-8 length of a string as a JSON string literal, quotes included. */
function quotedLength(text: string): number {
  let bytes = 2
  for (let index = 0; index < text.length; index++) {
    const code = text.charCodeAt(index)
    if (code === 0x22 || code === 0x5c) bytes += 2
    else if (code < 0x20)
      bytes += code === 8 || code === 9 || code === 10 || code === 12 || code === 13 ? 2 : 6
    else if (code < 0x80) bytes += 1
    else if (code < 0x800) bytes += 2
    else if (code >= 0xd800 && code <= 0xdfff) {
      const next = index + 1 < text.length ? text.charCodeAt(index + 1) : 0
      if (code <= 0xdbff && next >= 0xdc00 && next <= 0xdfff) {
        bytes += 4
        index++
      } else bytes += 6 // a lone surrogate is written escaped
    } else bytes += 3
  }
  return bytes
}

/**
 * Fingerprints of stored texts, one per entry key. A text equal (`===`) to the
 * one last hashed for its key is not hashed again, so a save hashes only what
 * changed. Every hash a build computes goes through `hash`.
 */
export class FingerprintCache {
  private readonly texts = new Map<EntryKey, { text: string; fp: string }>()
  readonly hash: (text: string) => string

  constructor(hash: (text: string) => string = fingerprint) {
    this.hash = hash
  }

  get(key: EntryKey, text: string): string {
    const known = this.texts.get(key)
    if (known && known.text === text) return known.fp
    const fp = this.hash(text)
    this.texts.set(key, { text, fp })
    return fp
  }

  clear(): void {
    this.texts.clear()
  }
}

/* ── contexts, keys and storage ──────────────────────────────────────── */

/**
 * The context on screen, decided by the storage the on-screen terminals use:
 * the preset grid (`grid`, whose panes write localStorage) also right after
 * Save As, when a named workspace is active but its panes are still the
 * grid's; a prepared grid on detached maps is its named workspace (`ws:` and
 * the FNV-1a 64 of its catalogue id), or `draft` once that was removed.
 */
export function workspaceContext(
  onDetachedMaps: boolean,
  activeWorkspaceId: string | null
): ChartSyncContext {
  if (!onDetachedMaps) return 'grid'
  return activeWorkspaceId !== null ? `ws:${fingerprint(activeWorkspaceId)}` : 'draft'
}

/** One stored drawings document: where it was kept and its text as stored. */
export interface ChartSyncEntry {
  context: ChartSyncContext
  pane: string
  instrument: string
  text: string
}

export function entryKey(context: ChartSyncContext, pane: string, instrument: string): EntryKey {
  return `${context}|${pane}|${instrument}`
}

export function parseEntryKey(key: EntryKey): {
  context: ChartSyncContext
  pane: string
  instrument: string
} {
  const first = key.indexOf('|')
  const second = key.indexOf('|', first + 1)
  return {
    context: key.slice(0, first) as ChartSyncContext,
    pane: key.slice(first + 1, second),
    instrument: key.slice(second + 1),
  }
}

export const validContext = (context: string): context is ChartSyncContext => CONTEXT.test(context)
const validPane = (pane: string) => PANE.test(pane)
const validInstrument = (instrument: string) =>
  instrument.length <= INSTRUMENT_MAX && INSTRUMENT.test(instrument)

/**
 * The entry key of a preset pane's localStorage key, or null when it is not
 * one: `oa-trading-p<N>-draw:<instrument>`. The unscoped `-draw` entry and
 * its `-draw-scoped` marker are not entries.
 */
export function gridEntryKey(storageKey: string): EntryKey | null {
  const match = GRID_ENTRY.exec(storageKey)
  return match ? entryKey('grid', match[1], match[2]) : null
}

/** Where a grid entry lives in localStorage. */
export function gridStorageKey(key: EntryKey): string {
  const { pane, instrument } = parseEntryKey(key)
  return `oa-trading-${pane}-draw:${instrument}`
}

/**
 * Every preset pane's drawings entry in `localStorage`, whatever is on
 * screen. A full scan, for a first run only. Storage that refuses to be read
 * throws, so a build never mistakes it for a browser that holds nothing.
 */
export function gridEntries(
  storage: Pick<Storage, 'length' | 'key' | 'getItem'>
): ChartSyncEntry[] {
  const entries: ChartSyncEntry[] = []
  for (const key of gridEntryKeys(storage)) {
    const text = storage.getItem(gridStorageKey(key))
    if (text === null) continue
    const { pane, instrument } = parseEntryKey(key)
    entries.push({ context: 'grid', pane, instrument, text })
  }
  return entries
}

/** The entry keys of `gridEntries`, sorted, without reading a text. */
export function gridEntryKeys(storage: Pick<Storage, 'length' | 'key'>): EntryKey[] {
  const keys: EntryKey[] = []
  for (let index = 0; index < storage.length; index++) {
    const name = storage.key(index)
    const key = name === null ? null : gridEntryKey(name)
    if (key) keys.push(key)
  }
  return keys.sort()
}

/* ── checking an entry as the server does ───────────────────────────── */

export type EntryCheck =
  | {
      ok: true
      document: DrawingsDocument
      /** UTF-8 length of the document as a request carries it. */
      bytes: number
    }
  | {
      ok: false
      /** `legacy`: a 1.9.x array, waiting for the drawing tier to migrate it. */
      reason: SkipReason | 'legacy'
    }

/** Whether a container nests deeper than the server walks: a non-empty one at the limit is too deep. */
function tooDeep(root: unknown): boolean {
  const stack: Array<[unknown, number]> = [[root, 1]]
  while (stack.length) {
    const [node, level] = stack.pop()!
    if (node === null || typeof node !== 'object') continue
    const children = Array.isArray(node) ? node : Object.values(node)
    if (children.length === 0) continue
    if (level + 1 > DEPTH_LIMIT) return true
    for (const child of children)
      if (child !== null && typeof child === 'object') stack.push([child, level + 1])
  }
  return false
}

/**
 * An entry checked with the server's rules, so one it would skip is never
 * sent: the context, pane and instrument patterns, a 1.9.x array migrated
 * with the library's `migrateDrawings` (when the drawing tier is loaded), an
 * object with an integer `version` the server accepts and a `drawings` list,
 * containers at most 64 deep, and at most 512 KiB as the server stores it.
 */
export function checkEntry(
  entry: ChartSyncEntry,
  migrate?: (legacy: unknown) => DrawingsDocument
): EntryCheck {
  if (!validContext(entry.context) || !validPane(entry.pane) || !validInstrument(entry.instrument))
    return { ok: false, reason: 'invalid' }
  let value: unknown
  try {
    value = JSON.parse(entry.text)
  } catch {
    return { ok: false, reason: 'invalid' }
  }
  if (Array.isArray(value)) {
    if (!migrate) return { ok: false, reason: 'legacy' }
    try {
      value = migrate(value)
    } catch {
      return { ok: false, reason: 'invalid' }
    }
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value))
    return { ok: false, reason: 'invalid' }
  if (tooDeep(value)) return { ok: false, reason: 'invalid' }
  const document = value as { version?: unknown; drawings?: unknown }
  if (typeof document.version !== 'number' || !Number.isInteger(document.version))
    return { ok: false, reason: 'invalid' }
  if (!(ACCEPTED_VERSIONS.drawings as readonly number[]).includes(document.version))
    return { ok: false, reason: 'unsupported_version' }
  if (!Array.isArray(document.drawings)) return { ok: false, reason: 'invalid' }
  const json = JSON.stringify(value)
  if (storedLength(json) > DOCUMENT_LIMIT) return { ok: false, reason: 'too_large' }
  return { ok: true, document: value as DrawingsDocument, bytes: utf8Length(json) }
}

let drawingMigration: Promise<(legacy: unknown) => DrawingsDocument> | null = null

/**
 * The library's 1.9.x migration, from the drawing tier, which is fetched only
 * when a legacy array is met: the tier is not loaded with the page for a
 * trader who never draws.
 */
export function loadDrawingMigration(): Promise<(legacy: unknown) => DrawingsDocument> {
  if (!drawingMigration) {
    const loading = import('openalgo-charts/draw').then((tier) => tier.migrateDrawings)
    drawingMigration = loading
    // A failed fetch is tried again with the next save.
    loading.catch(() => {
      if (drawingMigration === loading) drawingMigration = null
    })
  }
  return drawingMigration
}

/* ── the build ───────────────────────────────────────────────────────── */

/** The library's interval favourites document. */
export interface TimeframePreferencesDocument {
  version: 1
  favorites: readonly string[]
  custom: readonly string[]
}

export interface PresentList {
  context: ChartSyncContext
  pane: string
  instruments: string[]
}

/** What the page holds, read only for the parts a change marked dirty. */
export interface ChartSyncInput {
  /** The context on screen. */
  context: ChartSyncContext
  /** The grid on screen, captured per pane with fallbacks; called only when the workspace is dirty. */
  workspace: () => WorkspacePayload
  /**
   * One stored text; null when it is no longer stored; undefined when it
   * cannot be read now (its context is not on screen, its pane's chart is
   * gone, storage refused), which leaves it dirty and the server's copy alone.
   */
  entry: (key: EntryKey) => string | null | undefined
  timeframes: () => TimeframePreferencesDocument
  customIds: () => Record<string, string>
  /** Named workspaces removed from the catalogue, by context. */
  deleteContexts: readonly string[]
  /** Mirror only: the complete key list of each pane of the grid and the context on screen. */
  present?: readonly PresentList[]
  /** The drawing tier's migration, once loaded. */
  migrate?: (legacy: unknown) => DrawingsDocument
}

export type SettledState = 'taken' | 'kept' | 'skipped' | 'refused' | 'dropped'

export interface SettledEntry {
  /** Of this browser's text, the last time the server answered for it. */
  fp: string
  /** Server time the server took this browser's copy (`taken` only). */
  at?: string
  state: SettledState
  reason?: SkipReason
  /**
   * The server's copy was replaced while this entry's context was off screen,
   * so the new copy has nothing from it: it goes up again as `first_run`
   * (with `acked_at` when taken) the next time that context is on screen.
   * Any answer for the entry settles it afresh, without the flag.
   */
  rerun?: true
}

/** What this browser last had answered, per account, kept by the hook. */
export interface Settled {
  workspace?: string
  preferences?: string
  customIds?: string
  entries: Record<EntryKey, SettledEntry>
  /** Contexts whose prune the summary reported and this browser applied, with its time. */
  pruned?: Record<string, string>
}

/** The parts a change signal marked as possibly changed. */
export interface Dirty {
  workspace: boolean
  preferences: boolean
  customIds: boolean
  entries: Set<EntryKey>
}

export interface ChangedEntry {
  key: EntryKey
  context: ChartSyncContext
  pane: string
  instrument: string
  /** Null deletes the server's copy: it took this browser's, which holds it no more. */
  document: DrawingsDocument | null
  /** Of the stored text; null for a delete. */
  fp: string | null
  /** UTF-8 length of the document (or `null`) as the request carries it. */
  bytes: number
  /** First run after a replacement: when the old store had taken this text. */
  ackedAt?: string
}

/** A part or entry this browser does not send, recorded until its text changes. */
export interface LocalSkip {
  key: EntryKey
  fp: string
  reason: SkipReason
}

export interface ChartSyncChanges {
  mode: ChartSyncMode
  context: ChartSyncContext
  /** The workspace to send, or null. */
  workspace: WorkspacePayload | null
  /** Its fingerprint (context included), whenever it was built. */
  workspaceFp: string | null
  /** Built but not sent: over the server's limit. The context still goes. */
  workspaceSkip: SkipReason | null
  /** It could not be built: it stays dirty, and nothing is sent for it. */
  workspaceFailed: boolean
  preferences: { timeframes: TimeframePreferencesDocument } | null
  preferencesFp: string | null
  preferencesSkip: SkipReason | null
  customIds: Record<string, string> | null
  customIdsFp: string | null
  customIdsSkip: SkipReason | null
  entries: ChangedEntry[]
  /** Entries that failed `checkEntry`: never sent. */
  skips: LocalSkip[]
  /** Settled entries no longer stored that the server holds no copy of from here. */
  forget: EntryKey[]
  /** Dirty entries met as 1.9.x arrays before the drawing tier loaded. */
  pendingMigration: EntryKey[]
  /** Dirty entries that could not be read now: they stay dirty. */
  unreadable: EntryKey[]
  present: PresentList[]
  deleteContexts: string[]
  /** Sizes of the lead parts as a request carries them. */
  sizes: { workspace: number; preferences: number; customIds: number }
  /** Nothing to send, so no request. */
  empty: boolean
}

const EMPTY_IDS_FP = fingerprint('{}')

/**
 * The workspace as a device reads it: each pane's chart without its view, its
 * drawings or its alerts, through the library's parser.
 */
export function syncedWorkspace(payload: WorkspacePayload): WorkspacePayload {
  return parseWorkspacePayload({
    ...payload,
    panes: payload.panes.map((pane) => {
      const chart = { ...stripView(pane.chart as WidgetChartState) } as Record<string, unknown>
      delete chart.drawings
      delete chart.alerts
      return { ...pane, chart }
    }),
  })
}

/** The custom id map as the server takes it: well-formed ids and files only. */
function cleanIds(ids: Record<string, string>): Record<string, string> {
  const clean: Record<string, string> = {}
  for (const [id, file] of Object.entries(ids))
    if (CUSTOM_ID.test(id) && typeof file === 'string' && CUSTOM_FILE.test(file)) clean[id] = file
  return clean
}

/**
 * What to send, from what the page holds now, compared with what this browser
 * last settled.
 *
 * - `replace` reads only the dirty parts, and sends one only when its
 *   fingerprint differs from the settled one; a dirty entry this browser had
 *   settled as taken and no longer holds is a `null`.
 * - `first_run` sends every dirty part whatever was settled (the server's copy
 *   is new to this browser, or was replaced) and never a null; with
 *   `replaced`, an entry still as the old store took it carries `acked_at`.
 * - `mirror` sends every dirty part, with the complete key list of each pane
 *   in `present`.
 *
 * An entry failing `checkEntry` is returned as a local skip, never sent.
 */
export function buildChanges(
  input: ChartSyncInput,
  dirty: Dirty,
  settled: Settled,
  cache: FingerprintCache,
  mode: ChartSyncMode,
  options: { replaced?: boolean } = {}
): ChartSyncChanges {
  const compare = mode === 'replace'
  const changes: ChartSyncChanges = {
    mode,
    context: input.context,
    workspace: null,
    workspaceFp: null,
    workspaceSkip: null,
    workspaceFailed: false,
    preferences: null,
    preferencesFp: null,
    preferencesSkip: null,
    customIds: null,
    customIdsFp: null,
    customIdsSkip: null,
    entries: [],
    skips: [],
    forget: [],
    pendingMigration: [],
    unreadable: [],
    present: [],
    deleteContexts: [],
    sizes: { workspace: 0, preferences: 0, customIds: 0 },
    empty: true,
  }

  if (dirty.workspace) {
    try {
      const { activePaneId, ...rest } = syncedWorkspace(input.workspace())
      const json = JSON.stringify(rest)
      const fp = cache.hash(`${input.context}\n${json}`)
      changes.workspaceFp = fp
      if (!compare || fp !== settled.workspace) {
        if (storedLength(json) > WORKSPACE_LIMIT) changes.workspaceSkip = 'too_large'
        else {
          changes.workspace = { ...rest, activePaneId } as WorkspacePayload
          // The members as serialised: the rest, then the selection.
          changes.sizes.workspace = utf8Length(json) + 16 + quotedLength(activePaneId)
        }
      }
    } catch {
      changes.workspaceFailed = true
    }
  }

  if (dirty.preferences) {
    const timeframes = input.timeframes()
    const preferences = {
      timeframes: {
        version: 1 as const,
        favorites: [...timeframes.favorites],
        custom: [...timeframes.custom],
      },
    }
    const json = JSON.stringify(preferences)
    const fp = cache.hash(json)
    changes.preferencesFp = fp
    if (!compare || fp !== settled.preferences) {
      if (storedLength(json) > PREFERENCES_LIMIT) changes.preferencesSkip = 'too_large'
      else {
        changes.preferences = preferences
        changes.sizes.preferences = utf8Length(json)
      }
    }
  }

  if (dirty.customIds) {
    const ids = cleanIds(input.customIds())
    const json = JSON.stringify(ids)
    const fp = cache.hash(json)
    changes.customIdsFp = fp
    const differs =
      mode === 'mirror' ||
      (mode === 'first_run' ? json !== '{}' : fp !== (settled.customIds ?? EMPTY_IDS_FP))
    if (differs) {
      if (Object.keys(ids).length > CUSTOM_IDS_LIMIT) changes.customIdsSkip = 'invalid'
      else {
        changes.customIds = ids
        changes.sizes.customIds = utf8Length(json)
      }
    }
  }

  for (const key of [...dirty.entries].sort()) {
    const { context, pane, instrument } = parseEntryKey(key)
    const known = settled.entries[key]
    const text = input.entry(key)
    if (text === undefined) {
      changes.unreadable.push(key)
      continue
    }
    if (text === null) {
      if (!known) continue
      if (compare && known.state === 'taken')
        changes.entries.push({ key, context, pane, instrument, document: null, fp: null, bytes: 4 })
      else changes.forget.push(key)
      continue
    }
    const fp = cache.get(key, text)
    if (compare && known?.fp === fp) continue
    const checked = checkEntry({ context, pane, instrument, text }, input.migrate)
    if (!checked.ok) {
      if (checked.reason === 'legacy') changes.pendingMigration.push(key)
      else changes.skips.push({ key, fp, reason: checked.reason })
      continue
    }
    changes.entries.push({
      key,
      context,
      pane,
      instrument,
      document: checked.document,
      fp,
      bytes: checked.bytes,
      ...(mode === 'first_run' &&
      options.replaced &&
      known?.state === 'taken' &&
      known.fp === fp &&
      known.at
        ? { ackedAt: known.at }
        : {}),
    })
  }

  if (mode === 'mirror' && input.present)
    changes.present = input.present
      .filter((list) => validContext(list.context) && validPane(list.pane))
      .map((list) => ({ ...list, instruments: list.instruments.filter(validInstrument) }))

  changes.deleteContexts = [
    ...new Set(
      input.deleteContexts.filter(
        (context) => validContext(context) && context.startsWith('ws:') && context !== input.context
      )
    ),
  ]

  changes.empty = changesEmpty(changes)
  return changes
}

/** Whether `changes` holds nothing to send. */
export function changesEmpty(changes: ChartSyncChanges): boolean {
  return (
    changes.workspace === null &&
    changes.workspaceSkip === null &&
    changes.preferences === null &&
    changes.customIds === null &&
    changes.entries.length === 0 &&
    changes.present.length === 0 &&
    changes.deleteContexts.length === 0
  )
}

/**
 * Add the entries of `from` (a build of other dirty entries, in the same mode
 * against the same settled map) to `into`, so a large build can run in
 * chunks. The lead parts of `from` are ignored.
 */
export function mergeChanges(into: ChartSyncChanges, from: ChartSyncChanges): ChartSyncChanges {
  into.entries.push(...from.entries)
  into.skips.push(...from.skips)
  into.forget.push(...from.forget)
  into.pendingMigration.push(...from.pendingMigration)
  into.unreadable.push(...from.unreadable)
  into.empty = changesEmpty(into)
  return into
}

/* ── requests ────────────────────────────────────────────────────────── */

export interface RequestHead {
  mode: ChartSyncMode
  store_id: string | null
  base_revision: number | null
  writer: string
  library: string
}

type Nested<T> = Record<string, Record<string, Record<string, T>>>

export interface ChartSyncBody extends RequestHead {
  workspace_context?: ChartSyncContext
  workspace?: WorkspacePayload
  preferences?: { timeframes: TimeframePreferencesDocument }
  custom_ids?: Record<string, string>
  drawings?: Nested<DrawingsDocument | null>
  acked_at?: Nested<string>
  present?: Record<string, Record<string, string[]>>
  delete_contexts?: string[]
}

/** One request of a save, serialised once. */
export interface ChartSyncPart {
  body: ChartSyncBody
  /** Drawings entries in it. */
  entries: number
  /** The keys of those entries. */
  keys: EntryKey[]
  /** UTF-8 length of its JSON, chained on the largest store id and revision a reply can give. */
  bytes: number
  /** The JSON as sent, chained on the store id and revision the previous reply returned. */
  json(chain: { store_id: string | null; base_revision: number | null }): string
}

/** The chained head members at their largest: a 16-hex store id and a 16-digit revision. */
const CHAIN_BYTES = `"store_id":"${'f'.repeat(16)}","base_revision":${'9'.repeat(16)},`.length

/** A body being planned, with its exact serialised size kept as it grows. */
class BodyPlan {
  readonly body: ChartSyncBody
  size: number
  entries = 0
  items = 0
  readonly keys: EntryKey[] = []
  /** Members present per nested object: `drawings`, `drawings|ctx`, `drawings|ctx|pane`... */
  private readonly members = new Map<string, number>()

  constructor(body: ChartSyncBody, leadBytes: number) {
    this.body = body
    // `{` + the head members + `}`, the chained ones at their largest.
    this.size =
      2 +
      CHAIN_BYTES +
      quotedLength('mode') +
      1 +
      quotedLength(body.mode) +
      1 +
      quotedLength('writer') +
      1 +
      quotedLength(body.writer) +
      1 +
      quotedLength('library') +
      1 +
      quotedLength(body.library) +
      leadBytes
  }

  /** Bytes a new member `name` costs in the object at `path` (`''` is the body). */
  private member(path: string, name: string): number {
    const count = path === '' ? 1 : (this.members.get(path) ?? 0)
    return (count > 0 ? 1 : 0) + quotedLength(name) + 1
  }

  /** What adding `value` (of `bytes`) under `field[context][pane][instrument]` costs. */
  cost(field: string, context: string, pane: string, name: string | null, bytes: number): number {
    let cost = 0
    const top = this.members.has(field)
    if (!top) cost += this.member('', field) + 2
    const contextPath = `${field}|${context}`
    if (!this.members.has(contextPath)) cost += this.member(field, context) + 2
    if (name === null) return cost + this.member(contextPath, pane) + bytes
    const panePath = `${contextPath}|${pane}`
    if (!this.members.has(panePath)) cost += this.member(contextPath, pane) + 2
    return cost + this.member(panePath, name) + bytes
  }

  add(field: string, context: string, pane: string, name: string | null, cost: number): void {
    const bump = (path: string) => this.members.set(path, (this.members.get(path) ?? 0) + 1)
    if (!this.members.has(field)) this.members.set(field, 0)
    const contextPath = `${field}|${context}`
    if (!this.members.has(contextPath)) {
      bump(field)
      this.members.set(contextPath, 0)
    }
    if (name !== null) {
      const panePath = `${contextPath}|${pane}`
      if (!this.members.has(panePath)) {
        bump(contextPath)
        this.members.set(panePath, 0)
      }
      bump(panePath)
    } else bump(contextPath)
    this.size += cost
  }
}

function place<T>(
  target: Record<string, Record<string, Record<string, T>>>,
  context: string,
  pane: string,
  name: string,
  value: T
) {
  if (!target[context]) target[context] = {}
  const panes = target[context]
  if (!panes[pane]) panes[pane] = {}
  panes[pane][name] = value
}

/**
 * The changes as request bodies of at most `limits.bytes` (UTF-8 length of
 * the JSON, with room kept for the store id and revision each part is chained
 * on) and at most `limits.entries` drawings entries. The first carries the
 * workspace and its context, the preferences, `custom_ids` and the contexts
 * to delete, with as many entries as fit; the next ones carry only entries.
 * An entry (with its `acked_at`), or one pane's `present` list, is never
 * split: one larger than the target travels alone. Each entry is sized once,
 * from what the build measured, and each body is serialised once. No changes,
 * no parts.
 */
export function splitRequests(
  changes: ChartSyncChanges,
  head: RequestHead,
  limits: { bytes: number; entries: number }
): ChartSyncPart[] {
  if (changes.empty) return []
  const headBody = (): ChartSyncBody => ({ ...head })
  const first = headBody()
  let lead = 0
  const leadMember = (name: string, bytes: number) => {
    lead += 1 + quotedLength(name) + 1 + bytes
  }
  if (changes.workspace || changes.workspaceSkip) {
    first.workspace_context = changes.context
    leadMember('workspace_context', quotedLength(changes.context))
  }
  if (changes.workspace) {
    first.workspace = changes.workspace
    leadMember('workspace', changes.sizes.workspace)
  }
  if (changes.preferences) {
    first.preferences = changes.preferences
    leadMember('preferences', changes.sizes.preferences)
  }
  if (changes.customIds) {
    first.custom_ids = changes.customIds
    leadMember('custom_ids', changes.sizes.customIds)
  }
  if (changes.deleteContexts.length) {
    first.delete_contexts = [...changes.deleteContexts]
    leadMember(
      'delete_contexts',
      2 +
        changes.deleteContexts.reduce((sum, context) => sum + quotedLength(context), 0) +
        changes.deleteContexts.length -
        1
    )
  }

  const plans = [new BodyPlan(first, lead)]
  const occupied = (plan: BodyPlan) => plan.items > 0 || (plan === plans[0] && lead > 0)
  const budget = Math.max(0, limits.bytes)

  for (const entry of changes.entries) {
    let plan = plans[plans.length - 1]
    const costIn = (target: BodyPlan) =>
      target.cost('drawings', entry.context, entry.pane, entry.instrument, entry.bytes) +
      (entry.ackedAt
        ? target.cost(
            'acked_at',
            entry.context,
            entry.pane,
            entry.instrument,
            quotedLength(entry.ackedAt)
          )
        : 0)
    let cost = costIn(plan)
    if (
      occupied(plan) &&
      (plan.size + cost > budget || plan.entries + 1 > Math.max(1, limits.entries))
    ) {
      plan = new BodyPlan(headBody(), 0)
      plans.push(plan)
      cost = costIn(plan)
    }
    if (!plan.body.drawings) plan.body.drawings = {}
    place(plan.body.drawings, entry.context, entry.pane, entry.instrument, entry.document)
    const drawn = plan.cost('drawings', entry.context, entry.pane, entry.instrument, entry.bytes)
    plan.add('drawings', entry.context, entry.pane, entry.instrument, drawn)
    if (entry.ackedAt) {
      if (!plan.body.acked_at) plan.body.acked_at = {}
      place(plan.body.acked_at, entry.context, entry.pane, entry.instrument, entry.ackedAt)
      plan.add('acked_at', entry.context, entry.pane, entry.instrument, cost - drawn)
    }
    plan.entries++
    plan.items++
    plan.keys.push(entry.key)
  }

  for (const list of changes.present) {
    let plan = plans[plans.length - 1]
    const bytes =
      2 +
      list.instruments.reduce((sum, instrument) => sum + quotedLength(instrument), 0) +
      Math.max(0, list.instruments.length - 1)
    let cost = plan.cost('present', list.context, list.pane, null, bytes)
    if (occupied(plan) && plan.size + cost > budget) {
      plan = new BodyPlan(headBody(), 0)
      plans.push(plan)
      cost = plan.cost('present', list.context, list.pane, null, bytes)
    }
    if (!plan.body.present) plan.body.present = {}
    const present = plan.body.present
    if (!present[list.context]) present[list.context] = {}
    present[list.context][list.pane] = [...list.instruments]
    plan.add('present', list.context, list.pane, null, cost)
    plan.items++
  }

  return plans
    .filter((plan, index) => index === 0 || plan.items > 0)
    .map((plan) => {
      const { store_id: _store, base_revision: _revision, ...rest } = plan.body
      const text = JSON.stringify(rest)
      return {
        body: plan.body,
        entries: plan.entries,
        keys: plan.keys,
        bytes: plan.size,
        json: ({ store_id, base_revision }) =>
          `{"store_id":${store_id === null ? 'null' : `"${store_id}"`},"base_revision":${
            base_revision === null ? 'null' : String(base_revision)
          },${text.slice(1)}`,
      }
    })
}

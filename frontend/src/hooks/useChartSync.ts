/**
 * Saves the /trading chart setup to the server for devices, a moment after a
 * change (docs/prd/chart-sync.md, "Web write path").
 *
 * Nothing about it is visible to a trader whose server reports no device
 * reading charts (`devices_reading` false): no toast, no wait, no slower
 * chart. The chart's own store stays `localStorage`; this only reads it.
 *
 * - **What counts as a change** comes from the signal: a stored drawing marks
 *   that entry, a stored chart setting, a study pane moved and the page's own
 *   layout changes mark the workspace, interval favourites the preferences.
 *   An alert, a history load, a pan, a zoom or a click mark nothing.
 * - **When it saves:** 2 s after the last signal, one save at a time; a
 *   `replace` only from a visible page that has had a pointer or key input
 *   since it loaded (one held back only by that is sent on the first input).
 * - **At load,** once a first run was acknowledged, one summary: a replaced
 *   server copy runs the first run again, pruned contexts are forgotten, and
 *   a change left pending at the last close is sent or, when another browser
 *   saved since, settled as dropped.
 * - **First run:** with nothing acknowledged yet, or after the server's copy
 *   was replaced, every grid entry and every entry of the context on screen
 *   goes up as `first_run`, read in idle chunks, in parts, acknowledged after
 *   the last. Every part answered is settled, whatever the answer. A part it
 *   could not build or read then (a chart with no instrument yet) still goes
 *   as `first_run` later, never as `replace`, unless the trader changes it.
 * - **Over a replaced copy** the first run also marks what every other
 *   context had settled: it goes up as `first_run`, with `acked_at`, when
 *   that context is next on screen, after a reload too. A change waiting or
 *   pending for another context is kept, and goes as `replace` then. Until
 *   the run is acknowledged, `:ack` says the copy was replaced, so a run cut
 *   short (a closed tab, the retries run out) runs again as one.
 * - **A part that cannot be built or read now** waits: it is tried again with
 *   the next save or history load, never on a timer.
 * - **Failures** are kept to `console.debug` and retried a few times; a 400 is
 *   final for its body (a CSRF one is resent once with a fresh token), a 413
 *   splits further. Every promise is caught.
 */
import type { WorkspacePayload } from 'openalgo-charts/workspace'
import { useCallback, useEffect, useInsertionEffect, useRef, useState } from 'react'
import {
  type ChartSyncSaveReply,
  chartSyncToken,
  getChartSyncSummary,
  putChartSyncState,
} from '@/api/chartSync'
import {
  buildChanges,
  type ChartSyncChanges,
  type ChartSyncContext,
  type ChartSyncInput,
  type ChartSyncMode,
  type ChartSyncPart,
  changesEmpty,
  chartSyncLibrary,
  type Dirty,
  ENTRIES_FLOOR,
  type EntryKey,
  entryKey,
  FingerprintCache,
  loadDrawingMigration,
  mergeChanges,
  type PresentList,
  parseEntryKey,
  REQUEST_ENTRIES,
  REQUEST_FLOOR,
  REQUEST_LIMIT,
  type Settled,
  type SkipReason,
  splitRequests,
  type TimeframePreferencesDocument,
} from '@/lib/trading/chartSync'
import { ChartSyncStore, type ChartSyncStoreOptions } from '@/lib/trading/chartSyncStore'
import type { SetupChange } from '@/lib/trading/terminal'
import { showToast } from '@/utils/toast'

/** What the page tells chart sync. */
export type ChartSyncSignal =
  | { pane: string; change: SetupChange }
  | { page: 'workspace' | 'preferences' | 'context' | 'custom_ids' }
  | { removed: string }

/** What the page holds, read only when a save needs it. */
export interface ChartSyncSources {
  /** The context on screen. */
  context: ChartSyncContext
  /** The grid on screen, per pane with fallbacks. */
  workspace(): WorkspacePayload
  /** One entry's stored text: null when not stored, undefined when it cannot be read now. */
  entry(key: EntryKey): string | null | undefined
  timeframes(): TimeframePreferencesDocument
  customIds(): Record<string, string>
  /** Every grid entry key in localStorage: a full scan. */
  gridKeys(): EntryKey[]
  /** Every entry key the live panes of the context on screen hold (none for `grid`). */
  contextKeys(): EntryKey[]
  /** The pane ids on screen. */
  panes: readonly string[]
}

interface Options {
  account: string | null
  /** Null until the panes on screen are mounted. */
  sources: () => ChartSyncSources | null
  /** A workspace opening or a replay: saves wait, signals still count. */
  paused?: boolean
  /** Tests only: where the bookkeeping lives. */
  store?: ChartSyncStoreOptions
}

/** A stored value that is part of the workspace a device reads. */
const WORKSPACE_KEYS = new Set([
  'symbol',
  'interval',
  'ctype',
  'indicators',
  'chartsettings',
  'grid',
  'vol',
  'magnet',
  'magnet-mode',
  'stay',
  'comparisons',
])
const DEBOUNCE_MS = 2000
const SOURCES_WAIT_MS = 1000
const RETRY_DELAYS = [5_000, 15_000, 60_000, 300_000]
const RATE_LIMIT_MS = 60_000
const CONFLICT_RETRIES = 3
const FAILING_TOAST_MS = 120_000
const CHUNK_MS = 8
/** The request targets after each 413: halved twice, then one entry per request. */
const LADDER = [
  { bytes: REQUEST_LIMIT, entries: REQUEST_ENTRIES },
  { bytes: REQUEST_LIMIT / 2, entries: REQUEST_ENTRIES / 2 },
  { bytes: REQUEST_FLOOR, entries: ENTRIES_FLOOR },
  { bytes: 0, entries: 1 },
]

export const CHART_SYNC_MESSAGES = {
  failing: 'Chart setup could not be saved for your devices. This chart is unchanged.',
  layout: 'This chart layout has too many studies to share with your devices.',
  credential:
    'A setting on this chart holds one of your saved keys or tokens. It was not shared with your devices.',
  drawings: (symbol: string) =>
    `Drawings on ${symbol} are too many to share with your devices. They stay on this chart.`,
}

function debug(...args: unknown[]): void {
  try {
    console.debug('chart sync:', ...args)
  } catch {
    // Diagnostics only.
  }
}

/** The symbol of an instrument key, as a trader reads it. */
function symbolOf(key: EntryKey): string {
  const { instrument } = parseEntryKey(key)
  const part = instrument.includes(':') ? instrument.slice(instrument.indexOf(':') + 1) : instrument
  try {
    return decodeURIComponent(part)
  } catch {
    return part
  }
}

const emptyDirty = (): Dirty => ({
  workspace: false,
  preferences: false,
  customIds: false,
  entries: new Set(),
})

const anyDirty = (dirty: Dirty): boolean =>
  dirty.workspace || dirty.preferences || dirty.customIds || dirty.entries.size > 0

/** Add the parts of `from` to `into`. */
function addDirty(into: Dirty, from: Dirty): void {
  if (from.workspace) into.workspace = true
  if (from.preferences) into.preferences = true
  if (from.customIds) into.customIds = true
  for (const key of from.entries) into.entries.add(key)
}

/** What a build could not make or read now: the parts to try again. */
function leftOver(changes: ChartSyncChanges): Dirty {
  const left = emptyDirty()
  left.workspace = changes.workspaceFailed
  for (const key of changes.unreadable) left.entries.add(key)
  return left
}

function forgetContext(settled: Settled, context: string, pane?: string): void {
  const prefix = pane === undefined ? `${context}|` : `${context}|${pane}|`
  for (const key of Object.keys(settled.entries))
    if (key.startsWith(prefix)) delete settled.entries[key]
}

/** Run `work` over `items` in idle chunks of at most 8 ms. */
function inIdleChunks<T>(items: T[], work: (item: T) => void, alive: () => boolean): Promise<void> {
  return new Promise((resolve) => {
    if (!items.length) return resolve()
    let index = 0
    const idle =
      typeof globalThis.requestIdleCallback === 'function'
        ? (callback: () => void) => globalThis.requestIdleCallback(callback, { timeout: 1000 })
        : (callback: () => void) => setTimeout(callback, 0)
    const chunk = () => {
      if (!alive()) return resolve()
      const started = performance.now()
      do work(items[index++])
      while (index < items.length && performance.now() - started < CHUNK_MS)
      if (index < items.length) idle(chunk)
      else resolve()
    }
    idle(chunk)
  })
}

interface Host {
  sources(): ChartSyncSources | null
  paused(): boolean
  onDevicesReading(value: boolean): void
}

type Outcome = 'done' | 'retry' | 'replaced' | 'stopped'

/** One account's saves, for the life of the page (or of the account on it). */
class ChartSyncOwner {
  readonly store: ChartSyncStore
  private readonly cache = new FingerprintCache()
  private readonly host: Host
  private live = true
  private dirty: Dirty = emptyDirty()
  /**
   * Parts a save could not build or read now (a chart with no instrument yet,
   * storage refused, the drawing tier not fetched, an entry of a context off
   * screen). They go back into the next save or with the next history load,
   * never on a timer of their own.
   */
  private waiting: Dirty = emptyDirty()
  /**
   * The same, left by a first run: sent as `first_run` once they can be,
   * because this browser's first run never replaces another browser's setup.
   * A trader change to one of them sends it as `replace` instead. Kept for the
   * page's life only: at close they are not written as `:pending`, which
   * would send them as `replace`. (What another context had settled when a
   * first run went over a replaced copy is marked `rerun` in the settled map
   * instead, which outlives the page, and joins these when that context is
   * on screen: `reopen`.)
   */
  private firstLeft: { dirty: Dirty; replaced: boolean } | null = null
  private readonly deleteQueue = new Set<string>()
  /** The context last seen on screen. */
  private context: ChartSyncContext | null = null
  /** The context changed: its never-settled entries are still to be marked. */
  private contextChanged = false
  private started = false
  /** 401: nothing more until the page loads again. */
  private stopped = false
  /** A first run is due: none acknowledged yet, or the server's copy was replaced. */
  private firstRun: { replaced: boolean } | null = null
  /** A change pending from the last close that the server still matches: sent without input. */
  private sendWithoutInput = false
  /** The pending change said `all`: every part is a candidate. */
  private pendingAll = false
  /** Pending keys another browser's save beat, to settle as dropped. */
  private drop: string[] | 'all' | null = null
  private input = false
  private heldByInput = false
  private heldByHidden = false
  private timer: ReturnType<typeof setTimeout> | null = null
  private chain: Promise<void> = Promise.resolve()
  private queued = false
  private retries = 0
  private retryDelay: number | undefined
  private failingSince: number | null = null
  private readonly shown = new Set<string>()
  private devicesReading = false
  private readonly detach: Array<() => void> = []

  constructor(account: string, host: Host, store: ChartSyncStoreOptions = {}) {
    this.store = new ChartSyncStore(account, store)
    this.host = host
  }

  start(): void {
    const onInput = () => {
      if (this.input) return
      this.input = true
      if (this.heldByInput) {
        this.heldByInput = false
        this.kick()
      }
    }
    const onVisibility = () => {
      if (!visible()) return this.keepPending()
      this.store.setPending(null)
      if (this.heldByHidden) {
        this.heldByHidden = false
        this.kick()
      }
    }
    const onPageHide = () => this.keepPending()
    const options = { capture: true }
    window.addEventListener('pointerdown', onInput, options)
    window.addEventListener('keydown', onInput, options)
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pagehide', onPageHide)
    this.detach.push(() => {
      window.removeEventListener('pointerdown', onInput, options)
      window.removeEventListener('keydown', onInput, options)
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pagehide', onPageHide)
    })
    // The summary, a first run and a pending change start on their own.
    this.kick()
  }

  stop(): void {
    for (const off of this.detach.splice(0)) off()
    this.keepPending()
    this.live = false
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
    this.store.close()
  }

  /** Saves waited for a workspace or a replay; start again if anything is waiting. */
  resume(): void {
    if (this.live && this.started && (this.hasWork() || this.firstRun)) this.schedule()
  }

  /* ── signals ─────────────────────────────────────────────────────── */

  changed(signal: ChartSyncSignal): void {
    if (!this.live || this.stopped) return
    let context: ChartSyncContext = this.context ?? 'grid'
    try {
      context = this.host.sources()?.context ?? context
    } catch {
      // The page could not say: the last context seen stands.
    }
    const mark = (pane: string, key: string): boolean => {
      if (key.startsWith('draw:') && key.length > 5) {
        this.dirty.entries.add(entryKey(context, pane, key.slice(5)))
        return true
      }
      if (WORKSPACE_KEYS.has(key)) {
        this.dirty.workspace = true
        return true
      }
      return false
    }
    let marked = false
    if ('pane' in signal) {
      const { change } = signal
      if (change.kind === 'stored') marked = mark(signal.pane, change.key)
      else if (change.kind === 'layout') {
        this.dirty.workspace = true
        marked = true
      } else {
        for (const key of change.keys ?? []) marked = mark(signal.pane, key) || marked
        // A load marks nothing by itself. It lets a part that could not be
        // built before (a chart that had no instrument) be tried again.
        if (!marked && (this.wake() || this.hasWork()) && this.timer === null && !this.queued)
          this.schedule()
      }
    } else if ('removed' in signal) {
      this.deleteQueue.add(signal.removed)
      marked = true
    } else if (signal.page === 'custom_ids') {
      // Rides with the next save; never sends one by itself.
      this.dirty.customIds = true
    } else if (signal.page === 'context') {
      this.contextChanged = true
      this.dirty.workspace = true
      marked = true
    } else {
      if (signal.page === 'workspace') this.dirty.workspace = true
      else this.dirty.preferences = true
      marked = true
    }
    if (marked) {
      // What waited goes with this save.
      this.wake()
      this.retries = 0
      this.schedule()
    }
  }

  /** "Send this browser's charts to your devices": the server made to match this browser. */
  mirror(): Promise<void> {
    if (!this.live || this.stopped) return Promise.resolve()
    const work = this.chain.then(() => this.runMirror())
    this.chain = work.catch((error) => debug('the mirror save failed', error))
    return this.chain
  }

  /* ── scheduling ──────────────────────────────────────────────────── */

  private schedule(delay = DEBOUNCE_MS): void {
    if (!this.live || this.stopped) return
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = setTimeout(() => {
      this.timer = null
      this.kick()
    }, delay)
  }

  /** One run at a time; a request during one queues exactly one more. */
  private kick(): void {
    if (!this.live || this.queued) return
    this.queued = true
    this.chain = this.chain
      .then(async () => {
        this.queued = false
        await this.run()
      })
      .catch((error) => debug('a save failed', error))
  }

  /** Something to send now. Parts waiting to be built are not: nothing polls for them. */
  private hasWork(): boolean {
    const dirty = this.dirty
    return (
      dirty.workspace ||
      dirty.preferences ||
      dirty.entries.size > 0 ||
      this.deleteQueue.size > 0 ||
      this.pendingAll
    )
  }

  /** The waiting parts go back into the next save; true when a part waited. */
  private wake(): boolean {
    const waited = anyDirty(this.waiting)
    if (waited) {
      addDirty(this.dirty, this.waiting)
      this.waiting = emptyDirty()
    }
    return waited || this.firstLeft !== null
  }

  /* ── reading what the page holds ─────────────────────────────────── */

  private input_(source: ChartSyncSources, mode: ChartSyncMode): ChartSyncInput {
    return {
      context: source.context,
      workspace: () => source.workspace(),
      entry: (key) => {
        const { context } = parseEntryKey(key)
        if (context !== 'grid' && context !== source.context) return undefined
        try {
          return source.entry(key)
        } catch {
          return undefined
        }
      },
      timeframes: () => source.timeframes(),
      customIds: () => source.customIds(),
      deleteContexts: mode === 'replace' ? [...this.deleteQueue] : [],
    }
  }

  /** The changes for `dirty`, its entries read in idle chunks, legacy arrays migrated. */
  private async build(
    source: ChartSyncSources,
    dirty: Dirty,
    mode: ChartSyncMode,
    extra: Partial<ChartSyncInput> = {},
    options: { replaced?: boolean } = {}
  ): Promise<ChartSyncChanges> {
    const values = { ...this.input_(source, mode), ...extra }
    const settled = this.store.settled()
    const changes = buildChanges(
      values,
      { ...dirty, entries: new Set() },
      settled,
      this.cache,
      mode,
      options
    )
    const single = (key: EntryKey, migrate?: ChartSyncInput['migrate']) =>
      buildChanges(
        { ...values, deleteContexts: [], present: undefined, migrate },
        { ...emptyDirty(), entries: new Set([key]) },
        settled,
        this.cache,
        mode,
        options
      )
    await inIdleChunks(
      [...dirty.entries].sort(),
      (key) => mergeChanges(changes, single(key)),
      () => this.live
    )
    if (changes.pendingMigration.length) {
      const waiting = changes.pendingMigration
      changes.pendingMigration = []
      try {
        const migrate = await loadDrawingMigration()
        for (const key of waiting) mergeChanges(changes, single(key, migrate))
      } catch {
        // The drawing tier could not be fetched: those entries wait for the next save.
        changes.unreadable.push(...waiting)
      }
    }
    return changes
  }

  /* ── what the server answered ────────────────────────────────────── */

  private notify(id: string, message: string, kind: 'info' | 'error' = 'info'): void {
    if (!this.devicesReading || this.shown.has(id) || !this.live) return
    this.shown.add(id)
    if (kind === 'error') showToast.error(message)
    else showToast.info(message)
  }

  private noteDevices(value: unknown): void {
    if (typeof value !== 'boolean' || !this.live) return
    this.devicesReading = value
    this.host.onDevicesReading(value)
  }

  private settleSkips(changes: ChartSyncChanges): void {
    if (!changes.skips.length && !changes.forget.length) return
    this.store.update((settled) => {
      for (const skip of changes.skips)
        settled.entries[skip.key] = { fp: skip.fp, state: 'skipped', reason: skip.reason }
      for (const key of changes.forget) delete settled.entries[key]
    })
    for (const skip of changes.skips)
      if (skip.reason === 'too_large')
        this.notify(`drawings:${skip.key}`, CHART_SYNC_MESSAGES.drawings(symbolOf(skip.key)))
  }

  /** Every part of `part` as the server answered it, and what the save removed. */
  private settleReply(
    changes: ChartSyncChanges,
    part: ChartSyncPart,
    lead: boolean,
    reply: ChartSyncSaveReply
  ): void {
    const byKey = new Map(changes.entries.map((entry) => [entry.key, entry]))
    const keyOf = (item: unknown) =>
      Array.isArray(item) && item.length === 3
        ? entryKey(item[0] as ChartSyncContext, String(item[1]), String(item[2]))
        : null
    const kept = new Set((Array.isArray(reply.kept) ? reply.kept : []).map(keyOf))
    const skipped = new Map<string, SkipReason>()
    for (const skip of Array.isArray(reply.skipped) ? reply.skipped : [])
      skipped.set(
        entryKey(skip.context as ChartSyncContext, skip.pane, skip.instrument),
        skip.reason as SkipReason
      )
    this.store.update((settled) => {
      for (const key of part.keys) {
        const entry = byKey.get(key)
        if (!entry) continue
        if (entry.fp === null) delete settled.entries[key]
        else if (skipped.has(key))
          settled.entries[key] = { fp: entry.fp, state: 'skipped', reason: skipped.get(key) }
        else if (kept.has(key)) settled.entries[key] = { fp: entry.fp, state: 'kept' }
        else settled.entries[key] = { fp: entry.fp, state: 'taken', at: reply.saved_at }
      }
      if (lead) {
        if (changes.workspaceFp && (changes.workspace || changes.workspaceSkip))
          settled.workspace = changes.workspaceFp
        if (changes.preferencesFp && (changes.preferences || changes.preferencesSkip))
          settled.preferences = changes.preferencesFp
        if (changes.customIdsFp && (changes.customIds || changes.customIdsSkip))
          settled.customIds = changes.customIdsFp
        for (const context of changes.deleteContexts) forgetContext(settled, context)
      }
      for (const removed of Array.isArray(reply.removed) ? reply.removed : []) {
        if (removed.reason === 'pruned_empty') continue
        if (typeof removed.pane === 'string' && typeof removed.instrument === 'string') {
          const key = entryKey(
            removed.context as ChartSyncContext,
            removed.pane,
            removed.instrument
          )
          // Evicted over the budget: not sent again until its text changes.
          if (removed.reason === 'evicted')
            settled.entries[key] = {
              fp: settled.entries[key]?.fp ?? '',
              state: 'skipped',
              reason: 'over_budget',
            }
          else delete settled.entries[key]
        } else forgetContext(settled, removed.context, removed.pane)
      }
    })
    if (lead) for (const context of changes.deleteContexts) this.deleteQueue.delete(context)
    this.noteDevices(reply.devices_reading)
    if (lead && (reply.workspace === 'too_large' || changes.workspaceSkip === 'too_large'))
      this.notify('layout', CHART_SYNC_MESSAGES.layout)
    if (reply.removed_credentials > 0) this.notify('credential', CHART_SYNC_MESSAGES.credential)
    for (const [key, reason] of skipped)
      if (reason === 'too_large' || reason === 'over_budget')
        this.notify(`drawings:${key}`, CHART_SYNC_MESSAGES.drawings(symbolOf(key)))
  }

  /** A body the server refused as malformed: final for every part in it until its text changes. */
  private settleRefused(changes: ChartSyncChanges, part: ChartSyncPart, lead: boolean): void {
    const byKey = new Map(changes.entries.map((entry) => [entry.key, entry]))
    this.store.update((settled) => {
      for (const key of part.keys) {
        const entry = byKey.get(key)
        if (!entry) continue
        if (entry.fp === null) delete settled.entries[key]
        else settled.entries[key] = { fp: entry.fp, state: 'refused' }
      }
      if (lead) {
        if (changes.workspaceFp) settled.workspace = changes.workspaceFp
        if (changes.preferencesFp) settled.preferences = changes.preferencesFp
        if (changes.customIdsFp) settled.customIds = changes.customIdsFp
      }
    })
    if (lead) for (const context of changes.deleteContexts) this.deleteQueue.delete(context)
  }

  /* ── sending ─────────────────────────────────────────────────────── */

  /**
   * Send `all` in parts, each chained on the reply to the one before. On a
   * retry, what was not answered goes back into `unsent` (the dirty parts by
   * default).
   */
  private async send(
    all: ChartSyncChanges,
    mode: ChartSyncMode,
    unsent: Dirty = this.dirty
  ): Promise<Outcome> {
    // What this browser last acknowledged: none before its first run was, nor
    // after a replacement; a first run's leftovers go after it was.
    const ack = this.store.ack()
    let chain: { store_id: string | null; base_revision: number | null } = ack
      ? { store_id: ack.store_id, base_revision: ack.revision }
      : { store_id: null, base_revision: null }
    let rung = 0
    let left = all
    const sent = new Set<string>()
    const presentSent = new Set<string>()
    let leadSent = false
    let token = await chartSyncToken()
    let csrfResent = false
    let conflicts = 0
    let last: ChartSyncSaveReply | null = null
    const retry = (delay?: number): Outcome => {
      this.restore(all, sent, leadSent, unsent)
      this.retryDelay = delay
      return 'retry'
    }
    const answered = (part: ChartSyncPart, lead: boolean) => {
      for (const key of part.keys) sent.add(key)
      for (const [context, panes] of Object.entries(part.body.present ?? {}))
        for (const pane of Object.keys(panes)) presentSent.add(`${context}|${pane}`)
      if (lead) leadSent = true
    }

    split: while (!left.empty) {
      const parts = splitRequests(
        left,
        { mode, ...chain, writer: this.store.writer(), library: chartSyncLibrary() },
        LADDER[rung]
      )
      for (let index = 0; index < parts.length; index++) {
        const part = parts[index]
        const lead = index === 0 && !leadSent
        for (;;) {
          if (!this.live) return 'stopped'
          if (!token) return retry()
          const answer = await putChartSyncState(part.json(chain), token)
          if (!this.live) return 'stopped'
          if (answer.ok) {
            const reply = answer.data
            this.settleReply(left, part, lead, reply)
            answered(part, lead)
            conflicts = 0
            const replaced =
              chain.store_id !== null &&
              (reply.store_id !== chain.store_id ||
                (chain.base_revision !== null && reply.revision < chain.base_revision))
            chain = { store_id: reply.store_id, base_revision: reply.revision }
            last = reply
            if (replaced) return 'replaced'
            if (mode !== 'first_run')
              this.store.setAck({ store_id: reply.store_id, revision: reply.revision })
            break
          }
          debug('the server refused a save', answer.status, answer.reason ?? '')
          if (answer.status === 413) {
            if (rung < LADDER.length - 1) {
              rung++
              left = this.remainder(left, sent, presentSent, leadSent)
              continue split
            }
            // One entry, or the lead alone, refused at the floor: kept here until it changes.
            const byKey = new Map(left.entries.map((entry) => [entry.key, entry]))
            this.store.update((settled) => {
              for (const key of part.keys) {
                const fp = byKey.get(key)?.fp
                if (fp) settled.entries[key] = { fp, state: 'skipped', reason: 'too_large' }
                else delete settled.entries[key]
              }
              if (lead && left.workspaceFp) settled.workspace = left.workspaceFp
            })
            answered(part, lead)
            break
          }
          if (answer.status === 400 && answer.reason === 'csrf' && !csrfResent) {
            csrfResent = true
            token = await chartSyncToken()
            continue
          }
          if (answer.status === 400) {
            this.settleRefused(left, part, lead)
            answered(part, lead)
            break
          }
          if (answer.status === 409 && conflicts < CONFLICT_RETRIES) {
            conflicts++
            continue
          }
          if (answer.status === 401) {
            this.stopped = true
            return 'stopped'
          }
          return retry(answer.status === 429 ? RATE_LIMIT_MS : undefined)
        }
      }
      break
    }
    if (mode === 'first_run' && last)
      this.store.setAck({ store_id: last.store_id, revision: last.revision })
    return 'done'
  }

  /** What is left of `changes` once `sent` entries, present lists and (with `lead`) the lead went. */
  private remainder(
    changes: ChartSyncChanges,
    sent: Set<string>,
    presentSent: Set<string>,
    lead: boolean
  ): ChartSyncChanges {
    const rest: ChartSyncChanges = {
      ...changes,
      entries: changes.entries.filter((entry) => !sent.has(entry.key)),
      present: changes.present.filter((list) => !presentSent.has(`${list.context}|${list.pane}`)),
    }
    if (lead) {
      rest.workspace = null
      rest.workspaceSkip = null
      rest.preferences = null
      rest.preferencesSkip = null
      rest.customIds = null
      rest.customIdsSkip = null
      rest.deleteContexts = []
    }
    rest.empty = changesEmpty(rest)
    return rest
  }

  /** What was not answered goes back into `into`, for the next attempt. */
  private restore(
    changes: ChartSyncChanges,
    sent: Set<string>,
    leadSent: boolean,
    into: Dirty
  ): void {
    for (const entry of changes.entries) if (!sent.has(entry.key)) into.entries.add(entry.key)
    if (leadSent) return
    if (changes.workspace || changes.workspaceSkip) into.workspace = true
    if (changes.preferences || changes.preferencesSkip) into.preferences = true
    if (changes.customIds || changes.customIdsSkip) into.customIds = true
  }

  /* ── the runs ────────────────────────────────────────────────────── */

  private async startup(): Promise<void> {
    this.started = true
    const ack = this.store.ack()
    const pending = this.store.pending()
    if (!ack) {
      // A first run over a replaced copy that was cut short runs again as one.
      const replaced = this.store.replaced()
      this.firstRun = { replaced }
      if (pending) {
        this.store.setPending(null)
        if (replaced) this.markPending(pending.keys)
      }
      return
    }
    const summary = await getChartSyncSummary()
    if (!this.live) return
    if (!summary.ok) {
      if (summary.status === 401) this.stopped = true
      debug('the summary could not be read', summary.status)
      return
    }
    const data = summary.data
    this.noteDevices(data.devices_reading)
    if (data.store_id !== ack.store_id || data.revision < ack.revision) {
      // The server's copy was replaced: a restored backup, a reinstall, a fresh volume.
      this.store.setReplaced()
      this.firstRun = { replaced: true }
      if (pending) {
        this.store.setPending(null)
        // What the first run does not cover (another context's change, a
        // removed workspace) still goes, once its context is on screen.
        this.markPending(pending.keys)
      }
      return
    }
    const pruned =
      data.pruned_contexts && typeof data.pruned_contexts === 'object' ? data.pruned_contexts : {}
    this.store.update((settled) => {
      settled.pruned ??= {}
      for (const [context, at] of Object.entries(pruned)) {
        if (context === 'grid' || settled.pruned[context] === at) continue
        // Forgotten, so they go up again when that context is next on screen.
        forgetContext(settled, context)
        settled.pruned[context] = at
        if (context === this.context) this.contextChanged = true
      }
    })
    if (!pending) return
    this.store.setPending(null)
    if (pending.store_id === data.store_id && pending.revision === data.revision) {
      this.markPending(pending.keys)
      this.sendWithoutInput = true
    } else this.drop = pending.keys
  }

  private markPending(keys: string[] | 'all'): void {
    if (keys === 'all') {
      this.pendingAll = true
      return
    }
    this.markKeys(this.dirty, keys)
    for (const key of keys) if (key.startsWith('#delete:')) this.deleteQueue.add(key.slice(8))
  }

  private markKeys(dirty: Dirty, keys: string[]): void {
    for (const key of keys) {
      if (key === '#workspace') dirty.workspace = true
      else if (key === '#preferences') dirty.preferences = true
      else if (key === '#custom_ids') dirty.customIds = true
      else if (!key.startsWith('#')) dirty.entries.add(key)
    }
  }

  private markAll(dirty: Dirty, source: ChartSyncSources): void {
    dirty.workspace = true
    dirty.preferences = true
    dirty.customIds = true
    for (const key of source.gridKeys()) dirty.entries.add(key)
    if (source.context !== 'grid') for (const key of source.contextKeys()) dirty.entries.add(key)
  }

  /** A pending change another browser's later save beat: its current texts become settled. */
  private async dropPending(source: ChartSyncSources): Promise<void> {
    const keys = this.drop
    this.drop = null
    if (!keys) return
    const dirty = emptyDirty()
    if (keys === 'all') this.markAll(dirty, source)
    else this.markKeys(dirty, keys)
    const changes = await this.build(source, dirty, 'first_run')
    if (!this.live) return
    this.store.update((settled) => {
      if (changes.workspaceFp) settled.workspace = changes.workspaceFp
      if (changes.preferencesFp) settled.preferences = changes.preferencesFp
      if (changes.customIdsFp) settled.customIds = changes.customIdsFp
      for (const entry of changes.entries)
        if (entry.fp) settled.entries[entry.key] = { fp: entry.fp, state: 'dropped' }
      for (const skip of changes.skips)
        settled.entries[skip.key] = { fp: skip.fp, state: 'skipped', reason: skip.reason }
      for (const key of changes.forget) delete settled.entries[key]
      // Off screen now: settled with no text, so opening it sends nothing until it changes.
      for (const key of changes.unreadable) settled.entries[key] ??= { fp: '', state: 'dropped' }
    })
  }

  /**
   * The context now on screen was off screen when a first run went over a
   * replaced copy: what it had settled goes up as that first run would have
   * sent it, `first_run` with `acked_at`, without waiting for input. A trader
   * change to one of them still goes as `replace` (`runFirstLeft`).
   */
  private reopen(source: ChartSyncSources): void {
    if (source.context === 'grid') return
    const prefix = `${source.context}|`
    const keys: EntryKey[] = []
    for (const [key, entry] of Object.entries(this.store.settled().entries))
      if (entry.rerun && key.startsWith(prefix)) keys.push(key)
    if (!keys.length) return
    const left = this.firstLeft ?? { dirty: emptyDirty(), replaced: true }
    for (const key of keys) left.dirty.entries.add(key)
    // Outside a restore `acked_at` changes nothing on the server, so the
    // leftovers already there may carry it too.
    left.replaced = true
    this.firstLeft = left
  }

  /** The context now on screen: its never-settled entries are dirty, and the workspace. */
  private openContext(source: ChartSyncSources): void {
    this.contextChanged = false
    this.dirty.workspace = true
    if (source.context === 'grid') return
    const settled = this.store.settled()
    for (const key of source.contextKeys()) if (!settled.entries[key]) this.dirty.entries.add(key)
  }

  /**
   * An unsent change at close is kept for the next load. A first run sends
   * every part it covers again, so it keeps nothing, except over a replaced
   * copy: the next load runs that first run again, and a change it does not
   * cover (another context's) still goes when its context is on screen.
   */
  private keepPending(): void {
    if (!this.live || this.stopped) return
    if (this.firstRun && !this.firstRun.replaced) return
    const ack = this.store.ack()
    if (!this.firstRun && !ack) return
    if (!(this.hasWork() || anyDirty(this.waiting))) return
    // What waits to be built is unsent too.
    const unsent = emptyDirty()
    addDirty(unsent, this.dirty)
    addDirty(unsent, this.waiting)
    const keys: string[] = [...unsent.entries]
    if (unsent.workspace) keys.push('#workspace')
    if (unsent.preferences) keys.push('#preferences')
    if (unsent.customIds) keys.push('#custom_ids')
    for (const context of this.deleteQueue) keys.push(`#delete:${context}`)
    this.store.setPending({
      store_id: ack?.store_id ?? null,
      revision: ack?.revision ?? null,
      keys: this.pendingAll ? 'all' : keys,
    })
  }

  private async run(): Promise<void> {
    if (!this.live || this.stopped) return
    await this.store.ready
    if (!this.live) return
    if (!this.started) await this.startup()
    if (!this.live || this.stopped || this.host.paused()) return
    const source = this.host.sources()
    if (!source) {
      this.schedule(SOURCES_WAIT_MS)
      return
    }
    if (this.context !== source.context) {
      // A named workspace already on screen at load counts as opened.
      if (this.context !== null || source.context !== 'grid') {
        this.contextChanged = true
        this.dirty.workspace = true
      }
      this.context = source.context
      this.reopen(source)
    }
    if (this.drop) await this.dropPending(source)
    if (!this.live) return
    if (this.firstRun) return this.runFirst(source, this.firstRun.replaced)
    if (this.firstLeft) {
      // Like the first run, without waiting for input.
      const outcome = await this.runFirstLeft(source, this.firstLeft)
      if (!this.live) return
      if (outcome !== 'done') return this.finish(outcome)
    }

    const sendNow = this.sendWithoutInput
    if (!sendNow && !visible()) {
      this.heldByHidden = true
      return
    }
    if (!sendNow && !this.input) {
      this.heldByInput = true
      return
    }
    if (this.pendingAll) {
      this.pendingAll = false
      this.markAll(this.dirty, source)
    }
    if (this.contextChanged) this.openContext(source)
    // The custom id map rides with another change; it never sends a save by itself.
    if (!this.hasWork()) {
      this.sendWithoutInput = false
      return
    }

    const dirty = this.dirty
    this.dirty = emptyDirty()
    // An entry of a context not on screen cannot be read: it waits for it.
    for (const key of [...dirty.entries]) {
      const { context } = parseEntryKey(key)
      if (context !== 'grid' && context !== source.context) {
        dirty.entries.delete(key)
        this.waiting.entries.add(key)
      }
    }
    if (!dirty.workspace && !dirty.preferences && !dirty.entries.size && !this.deleteQueue.size) {
      // Only entries of a context off screen: they wait for it, and the map with them.
      if (dirty.customIds) this.dirty.customIds = true
      this.sendWithoutInput = false
      return
    }
    const changes = await this.build(source, dirty, 'replace')
    if (!this.live) return
    this.settleSkips(changes)
    // Not built or read now: tried again with the next save or history load.
    addDirty(this.waiting, leftOver(changes))
    // A context the server would refuse to delete (the one on screen) leaves the queue.
    for (const context of [...this.deleteQueue])
      if (!changes.deleteContexts.includes(context)) this.deleteQueue.delete(context)
    if (changes.empty) {
      this.sendWithoutInput = false
      return this.finish('done')
    }
    const outcome = await this.send(changes, 'replace')
    if (outcome !== 'retry') this.sendWithoutInput = false
    return this.finish(outcome)
  }

  private async runFirst(source: ChartSyncSources, replaced: boolean): Promise<void> {
    const covered = (key: EntryKey) => {
      const { context } = parseEntryKey(key)
      return context === 'grid' || context === source.context
    }
    const dirty = emptyDirty()
    this.markAll(dirty, source)
    // What was marked or waiting for the grid or the context on screen belongs
    // to this run now. Another context's is not covered by it: a trader change
    // waiting there still goes as `replace`, and a leftover of an earlier first
    // run as `first_run`, once that context is on screen.
    const waiting = emptyDirty()
    for (const from of [this.dirty, this.waiting])
      for (const key of from.entries) if (!covered(key)) waiting.entries.add(key)
    this.dirty = emptyDirty()
    this.waiting = waiting
    const earlier = emptyDirty()
    for (const key of this.firstLeft?.dirty.entries ?? [])
      if (!covered(key)) earlier.entries.add(key)
    const earlierReplaced = this.firstLeft?.replaced ?? false
    this.firstLeft = null
    this.pendingAll = false
    this.contextChanged = false
    if (replaced)
      // The new copy holds nothing of another context: what this browser had
      // settled there goes up again when that context is next on screen.
      this.store.update((settled) => {
        for (const [key, entry] of Object.entries(settled.entries))
          if (!covered(key)) entry.rerun = true
      })
    const changes = await this.build(source, dirty, 'first_run', {}, { replaced })
    if (!this.live) return
    this.settleSkips(changes)
    // A part not answered is part of the next attempt, which marks everything again.
    const outcome = await this.send(changes, 'first_run', emptyDirty())
    // Until this run is done, another context's leftovers stay with it.
    const left = outcome === 'done' ? leftOver(changes) : emptyDirty()
    addDirty(left, earlier)
    if (outcome === 'done') this.firstRun = null
    // A workspace no pane could give, or an entry not readable now, still goes
    // as `first_run`, with the next history load or save.
    if (anyDirty(left)) this.firstLeft = { dirty: left, replaced: replaced || earlierReplaced }
    return this.finish(outcome)
  }

  /** What a first run could not build or read, as `first_run`, unless the trader has changed it since. */
  private async runFirstLeft(
    source: ChartSyncSources,
    left: { dirty: Dirty; replaced: boolean }
  ): Promise<Outcome> {
    this.firstLeft = null
    const dirty = left.dirty
    // A trader change to the same part sends it as `replace`.
    for (const changed of [this.dirty, this.waiting]) {
      if (changed.workspace) dirty.workspace = false
      for (const key of changed.entries) dirty.entries.delete(key)
    }
    const later = emptyDirty()
    // An entry of a context not on screen cannot be read: it waits for it.
    for (const key of [...dirty.entries]) {
      const { context } = parseEntryKey(key)
      if (context !== 'grid' && context !== source.context) {
        dirty.entries.delete(key)
        later.entries.add(key)
      }
    }
    let outcome: Outcome = 'done'
    if (anyDirty(dirty)) {
      const changes = await this.build(source, dirty, 'first_run', {}, { replaced: left.replaced })
      if (!this.live) return 'stopped'
      this.settleSkips(changes)
      addDirty(later, leftOver(changes))
      if (!changes.empty) {
        // A part not answered stays a leftover of the first run.
        outcome = await this.send(changes, 'first_run', later)
        if (outcome === 'done') {
          this.failingSince = null
          this.retries = 0
        }
      }
    }
    // A replaced server copy runs the whole first run again.
    if (outcome !== 'replaced' && anyDirty(later))
      this.firstLeft = { dirty: later, replaced: left.replaced }
    return outcome
  }

  private async runMirror(): Promise<void> {
    await this.store.ready
    const source = this.host.sources()
    if (!source || !this.live || this.stopped || this.firstRun) return
    const dirty = emptyDirty()
    this.markAll(dirty, source)
    const lists = new Map<string, PresentList>()
    const list = (context: ChartSyncContext, pane: string) => {
      const id = `${context}|${pane}`
      let found = lists.get(id)
      if (!found) {
        found = { context, pane, instruments: [] }
        lists.set(id, found)
      }
      return found
    }
    for (const pane of source.panes) list(source.context, pane)
    for (const key of dirty.entries) {
      const { context, pane, instrument } = parseEntryKey(key)
      list(context, pane).instruments.push(instrument)
    }
    const changes = await this.build(source, dirty, 'mirror', { present: [...lists.values()] })
    if (!this.live) return
    this.settleSkips(changes)
    this.finish(await this.send(changes, 'mirror'))
  }

  private finish(outcome: Outcome): void {
    if (!this.live || outcome === 'stopped') return
    if (outcome === 'replaced') {
      this.store.setReplaced()
      this.firstRun = { replaced: true }
      this.kick()
      return
    }
    if (outcome === 'retry') {
      const now = Date.now()
      this.failingSince ??= now
      if (now - this.failingSince >= FAILING_TOAST_MS)
        this.notify('failing', CHART_SYNC_MESSAGES.failing, 'error')
      const delay = this.retryDelay ?? RETRY_DELAYS[this.retries]
      this.retryDelay = undefined
      this.retries++
      // Capped: after the last delay nothing is tried until the next change or load.
      if (delay !== undefined && this.retries <= RETRY_DELAYS.length) this.schedule(delay)
      return
    }
    this.failingSince = null
    this.retries = 0
    if (this.hasWork()) this.schedule()
    else this.store.setPending(null)
  }
}

function visible(): boolean {
  try {
    return document.visibilityState !== 'hidden'
  } catch {
    return true
  }
}

/**
 * Chart sync for the signed-in account: `changed` takes the page's signals,
 * `mirror` makes the server match this browser, `devicesReading` says whether
 * a device reads charts (and so whether anything about chart sync may show).
 */
export function useChartSync({ account, sources, paused = false, store }: Options) {
  const latest = useRef({ sources, paused, store })
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    latest.current = { sources, paused, store }
  })
  const ownerRef = useRef<ChartSyncOwner | null>(null)
  const [reading, setReading] = useState<{ account: string | null; value: boolean }>({
    account,
    value: false,
  })

  useEffect(() => {
    if (!account) return
    const owner: ChartSyncOwner = new ChartSyncOwner(
      account,
      {
        sources: () => latest.current.sources(),
        paused: () => latest.current.paused,
        onDevicesReading: (value) => {
          if (ownerRef.current !== owner) return
          setReading((previous) =>
            previous.account === account && previous.value === value ? previous : { account, value }
          )
        },
      },
      latest.current.store
    )
    ownerRef.current = owner
    owner.start()
    return () => {
      owner.stop()
      if (ownerRef.current === owner) ownerRef.current = null
    }
  }, [account])

  useEffect(() => {
    if (!paused) ownerRef.current?.resume()
  }, [paused])

  const changed = useCallback((signal: ChartSyncSignal) => {
    try {
      ownerRef.current?.changed(signal)
    } catch (error) {
      debug('a change could not be noted', error)
    }
  }, [])
  const mirror = useCallback(() => ownerRef.current?.mirror() ?? Promise.resolve(), [])

  return {
    changed,
    mirror,
    devicesReading: reading.account === account ? reading.value : false,
  }
}

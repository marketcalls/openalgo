/**
 * What this browser remembers about the chart setup it saved for devices, per
 * account (docs/prd/chart-sync.md, "Where the bookkeeping lives").
 *
 * The settled map (one fingerprint per part and entry, with what the server
 * answered) and the local skip records live in IndexedDB, database
 * `oa-chart-sync`, store `accounts`, one record per account, which has a quota
 * of its own. `localStorage` holds only three small keys per account:
 *
 * - `oa-chart-sync:<account>:writer`: this browser's random writer id;
 * - `:ack`: `{store_id, revision}` the server last acknowledged, or
 *   `{replaced: true}` from the moment the server's copy is found replaced
 *   until the first run over the new copy is acknowledged, so a first run
 *   cut short runs again as one over a replaced copy;
 * - `:pending`: `{store_id, revision, keys}` of a change still unsent when the
 *   page closed, at most 8 KiB (`keys: "all"` when the list would not fit).
 *
 * So chart sync never takes the `localStorage` space the terminal's own
 * drawing writes need. Every write that fails (a full quota, private mode) is
 * dropped silently; without IndexedDB the settled map lives in memory for the
 * page's life. Nothing here deletes a key it did not write.
 */
import type { Settled } from './chartSync'

export interface ChartSyncAck {
  store_id: string
  revision: number
}

export interface ChartSyncPending {
  store_id: string | null
  revision: number | null
  /** Entry keys and part names (`#workspace`, `#preferences`, `#custom_ids`, `#delete:<context>`). */
  keys: string[] | 'all'
}

const DATABASE = 'oa-chart-sync'
const STORE = 'accounts'
const PENDING_LIMIT = 8 * 1024
const WRITER_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'

type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem' | 'removeItem'>

function browserStorage(): Storage | null {
  try {
    return globalThis.localStorage ?? null
  } catch {
    return null
  }
}

function browserDatabase(): IDBFactory | null {
  try {
    return globalThis.indexedDB ?? null
  } catch {
    return null
  }
}

function freshWriter(): string {
  const bytes = new Uint8Array(16)
  try {
    crypto.getRandomValues(bytes)
  } catch {
    for (let index = 0; index < bytes.length; index++)
      bytes[index] = Math.floor(Math.random() * 256)
  }
  return Array.from(bytes, (byte) => WRITER_ALPHABET[byte % 64]).join('')
}

function isSettled(value: unknown): value is Settled {
  return (
    !!value &&
    typeof value === 'object' &&
    !!(value as Settled).entries &&
    typeof (value as Settled).entries === 'object'
  )
}

/** One request against the browser's database, as a promise. */
function done<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error ?? new Error('IndexedDB request failed'))
  })
}

function openDatabase(factory: IDBFactory): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = factory.open(DATABASE, 1)
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE)) request.result.createObjectStore(STORE)
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error ?? new Error('IndexedDB could not be opened'))
    request.onblocked = () => reject(new Error('IndexedDB is blocked'))
  })
}

export interface ChartSyncStoreOptions {
  /** The browser's IndexedDB by default; null keeps the settled map in memory. */
  indexedDB?: IDBFactory | null
  /** The browser's localStorage by default. */
  storage?: Storage | null
}

/** One account's bookkeeping. `ready` settles once IndexedDB has been read (or found missing). */
export class ChartSyncStore {
  readonly account: string
  readonly ready: Promise<void>
  private current: Settled = { entries: {} }
  private database: IDBDatabase | null = null
  private readonly storage: Storage | null
  private writing: Promise<void> = Promise.resolve()
  private queued = false
  private writerId: string | null = null
  private closed = false

  constructor(account: string, options: ChartSyncStoreOptions = {}) {
    this.account = account
    this.storage = options.storage === undefined ? browserStorage() : options.storage
    const factory = options.indexedDB === undefined ? browserDatabase() : options.indexedDB
    this.ready = factory ? this.load(factory) : Promise.resolve()
  }

  private async load(factory: IDBFactory): Promise<void> {
    try {
      const database = await openDatabase(factory)
      if (this.closed) {
        database.close()
        return
      }
      const stored = await done(
        database.transaction(STORE, 'readonly').objectStore(STORE).get(this.account)
      )
      this.database = database
      // Anything settled before the record was read is kept on top of it.
      if (isSettled(stored)) {
        const early = this.current
        this.current = { ...stored, ...early, entries: { ...stored.entries, ...early.entries } }
        if (stored.pruned || early.pruned)
          this.current.pruned = { ...stored.pruned, ...early.pruned }
        if (Object.keys(early.entries).length) this.persist()
      }
    } catch {
      // No database (private mode, blocked, an old record unreadable): memory only.
      this.database = null
    }
  }

  private key(name: string): string {
    return `oa-chart-sync:${this.account}:${name}`
  }

  private read(name: string): unknown {
    try {
      const raw = this.storage?.getItem(this.key(name))
      return raw ? JSON.parse(raw) : null
    } catch {
      return null
    }
  }

  private write(name: string, value: unknown): void {
    try {
      if (value === null) this.storage?.removeItem(this.key(name))
      else this.storage?.setItem(this.key(name), JSON.stringify(value))
    } catch {
      // A full quota or blocked storage: dropped, never at the terminal's cost.
    }
  }

  /** The settled map, in memory. Change it only through `update`. */
  settled(): Settled {
    return this.current
  }

  /** Change the settled map; it is written to IndexedDB once the change settles. */
  update(change: (settled: Settled) => void): void {
    change(this.current)
    this.persist()
  }

  /** Write the map once the changes in this turn are made: one write for many. */
  private persist(): void {
    if (!this.database || this.queued || this.closed) return
    this.queued = true
    this.writing = this.writing.then(async () => {
      this.queued = false
      const database = this.database
      if (!database || this.closed) return
      try {
        const transaction = database.transaction(STORE, 'readwrite')
        transaction.objectStore(STORE).put(structuredClone(this.current), this.account)
        await new Promise<void>((resolve, reject) => {
          transaction.oncomplete = () => resolve()
          transaction.onerror = () => reject(transaction.error)
          transaction.onabort = () => reject(transaction.error)
        })
      } catch {
        // A full or broken database: the map stays in memory for this page.
      }
    })
  }

  /** Resolves once every change so far has been written (or given up). */
  flushed(): Promise<void> {
    return this.writing
  }

  /** This browser's writer id, minted once and kept beside the account. */
  writer(): string {
    if (this.writerId) return this.writerId
    const stored = this.read('writer')
    if (typeof stored === 'string' && /^[A-Za-z0-9_-]{16}$/.test(stored)) this.writerId = stored
    else {
      this.writerId = freshWriter()
      this.write('writer', this.writerId)
    }
    return this.writerId
  }

  ack(): ChartSyncAck | null {
    const value = this.read('ack') as Partial<ChartSyncAck> | null
    return value &&
      typeof value.store_id === 'string' &&
      typeof value.revision === 'number' &&
      Number.isInteger(value.revision)
      ? { store_id: value.store_id, revision: value.revision }
      : null
  }

  /** Written in place of the replaced mark, which it clears. */
  setAck(ack: ChartSyncAck | null): void {
    this.write('ack', ack && { store_id: ack.store_id, revision: ack.revision })
  }

  /** The server's copy was found replaced, and no first run over the new copy is acknowledged yet. */
  replaced(): boolean {
    const value = this.read('ack') as { replaced?: unknown } | null
    return !!value && typeof value === 'object' && value.replaced === true
  }

  /**
   * The server's copy was replaced: the acknowledgement gives way to a mark
   * that lasts until the next `setAck`. The old one is removed first, so a
   * mark the browser refuses to write never leaves it behind, to be found
   * replaced again by every save.
   */
  setReplaced(): void {
    this.write('ack', null)
    this.write('ack', { replaced: true })
  }

  pending(): ChartSyncPending | null {
    const value = this.read('pending') as Partial<ChartSyncPending> | null
    if (!value || typeof value !== 'object') return null
    const keys =
      value.keys === 'all'
        ? 'all'
        : Array.isArray(value.keys) && value.keys.every((key) => typeof key === 'string')
          ? value.keys
          : null
    if (!keys) return null
    return {
      store_id: typeof value.store_id === 'string' ? value.store_id : null,
      revision: typeof value.revision === 'number' ? value.revision : null,
      keys,
    }
  }

  /** At most 8 KiB: a list that would not fit is written as `keys: "all"`. */
  setPending(pending: ChartSyncPending | null): void {
    if (pending && pending.keys !== 'all' && JSON.stringify(pending).length > PENDING_LIMIT)
      this.write('pending', { ...pending, keys: 'all' })
    else this.write('pending', pending)
  }

  close(): void {
    this.closed = true
    const database = this.database
    this.database = null
    void this.writing.finally(() => database?.close())
  }
}

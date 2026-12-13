/**
 * What each running turn is doing now, held outside the page's state.
 *
 * A status frame changes one line under one answer. Kept here, keyed by the
 * answer, it re-renders only the line that shows it: the thread, the message
 * list and the composer never hear of it. The sidebar's words for a chat's
 * step live here too, keyed by conversation, fed by the `agent_status` event.
 */

import { useSyncExternalStore } from 'react'
import type { StatusStep } from './stream'

export type { StatusStep }

export interface LiveStatus {
  /** The server's words, or empty for the page's own words for `step`. */
  phrase: string
  step: StatusStep
}

/** The sidebar's words for each kind of step: never a symbol, a query or a file. */
export const STEP_WORDS: Readonly<Record<StatusStep, string>> = {
  thinking: 'Thinking',
  writing: 'Writing the answer',
  waiting: 'Waiting for you',
  asking: 'Asking you',
  prices: 'Checking prices',
  options: 'Reading option data',
  account: 'Looking at your account',
  orders: 'Working on an order',
  charts: 'Drawing a chart',
  analysis: 'Running the numbers',
  symbols: 'Looking up symbols',
  web: 'Searching the web',
  connector: 'Using a connector',
  memory: 'Updating notes',
  building: 'Writing code',
  planning: 'Setting a reminder',
  reading: 'Reading up',
  working: 'Working',
}

export function isStatusStep(value: unknown): value is StatusStep {
  return typeof value === 'string' && Object.hasOwn(STEP_WORDS, value)
}

type Listener = () => void

const FRAME_MS = 16

function nextFrame(run: () => void): void {
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run)
  else setTimeout(run, FRAME_MS)
}

/**
 * One value per key. The listeners of a key that changed hear of it once per
 * animation frame, however many frames arrived in between.
 */
class KeyedStore<K, V> {
  private readonly values = new Map<K, V>()
  private readonly listeners = new Map<K, Set<Listener>>()
  private readonly dirty = new Set<K>()
  private scheduled = false

  get(key: K): V | null {
    return this.values.get(key) ?? null
  }

  set(key: K, value: V | null, same: (a: V, b: V) => boolean): void {
    const before = this.values.get(key)
    if (value === null) {
      if (before === undefined) return
      this.values.delete(key)
    } else {
      if (before !== undefined && same(before, value)) return
      this.values.set(key, value)
    }
    this.changed(key)
  }

  private changed(key: K): void {
    this.dirty.add(key)
    if (this.scheduled) return
    this.scheduled = true
    nextFrame(() => this.flush())
  }

  private flush(): void {
    this.scheduled = false
    const keys = [...this.dirty]
    this.dirty.clear()
    for (const key of keys) for (const listener of this.listeners.get(key) ?? []) listener()
  }

  subscribe(key: K, listener: Listener): () => void {
    let set = this.listeners.get(key)
    if (!set) {
      set = new Set()
      this.listeners.set(key, set)
    }
    set.add(listener)
    return () => {
      set.delete(listener)
      if (set.size === 0) this.listeners.delete(key)
    }
  }

  clear(): void {
    const keys = [...this.values.keys()]
    this.values.clear()
    for (const key of keys) this.changed(key)
  }
}

const turns = new KeyedStore<string, LiveStatus>()
const chats = new KeyedStore<number, StatusStep>()

const sameStatus = (a: LiveStatus, b: LiveStatus) => a.phrase === b.phrase && a.step === b.step
const sameStep = (a: StatusStep, b: StatusStep) => a === b

/** Note what the answer `answerId` is doing now; null once its turn ends. */
export function putTurnStatus(answerId: string, status: LiveStatus | null): void {
  turns.set(answerId, status, sameStatus)
}

export function turnStatus(answerId: string): LiveStatus | null {
  return turns.get(answerId)
}

/** The live status of one answer, re-rendering only when it changes. */
export function useTurnStatus(answerId: string): LiveStatus | null {
  return useSyncExternalStore(
    (listener) => turns.subscribe(answerId, listener),
    () => turns.get(answerId),
    () => null
  )
}

/** Note the kind of step a chat's turn is on; null once it ends. */
export function putChatStep(conversationId: number, step: StatusStep | null): void {
  chats.set(conversationId, step, sameStep)
}

/** The kind of step a chat's running turn is on, for its sidebar row. */
export function useChatStep(conversationId: number): StatusStep | null {
  return useSyncExternalStore(
    (listener) => chats.subscribe(conversationId, listener),
    () => chats.get(conversationId),
    () => null
  )
}

export function _resetLiveStatusForTests(): void {
  turns.clear()
  chats.clear()
}

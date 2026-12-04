import { useCallback, useEffect, useRef, useState } from 'react'
import { optionChainApi } from '@/api/option-chain'
import {
  choosePremiumExpiry,
  contractParts,
  expiryClose,
  makePremiumPair,
  normalizeExpiry,
  type PremiumIndex,
  type PremiumPair,
  premiumExchange,
  shiftPremiumPair,
} from '@/lib/trading/premiumWorkspace'
import type { OptionChainResponse } from '@/types/option-chain'

export interface PremiumPaneHandle {
  pair(): PremiumPair | null
  pinned(): boolean
  validate(pair: PremiumPair): Promise<void>
  apply(pair: PremiumPair): Promise<boolean>
  clear(): void
  supports(interval: string): boolean
  interval(interval: string): boolean
}

export function usePremiumGroup(
  index: PremiumIndex,
  count: number,
  apiKey: string | undefined,
  scope?: string
) {
  const handles = useRef(new Map<number, PremiumPaneHandle>())
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const alive = useRef(true)
  const [message, setMessage] = useState('')
  const [expiries, setExpiries] = useState<string[]>([])
  const [expiry, setExpiry] = useState('')
  const [chain, setChain] = useState<OptionChainResponse | null>(null)
  const [spacing, setSpacing] = useState(() => {
    try {
      const n = scope ? Number(localStorage.getItem(`${scope}-spacing`)) : 0
      if ([50, 100, 200, 500].includes(n)) return n
    } catch {
      /* defaults */
    }
    return index === 'NIFTY' ? 50 : 100
  })
  useEffect(() => {
    if (scope) {
      try {
        localStorage.setItem(`${scope}-spacing`, String(spacing))
      } catch {
        /* visit only */
      }
    }
  }, [scope, spacing])
  const [undo, setUndo] = useState<Array<[number, PremiumPair]>>([])
  const [proposal, setProposal] = useState<Array<[number, PremiumPair]>>([])
  const initialized = useRef(false)
  const register = useCallback((slot: number, handle: PremiumPaneHandle | null) => {
    if (handle) handles.current.set(slot, handle)
    else handles.current.delete(slot)
    setRevision((n) => n + 1)
  }, [])
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  async function transact(targets: Array<[number, PremiumPair]>, remember = true) {
    if (!targets.length) throw new Error('Select at least one unpinned chart.')
    const checks = await Promise.allSettled(
      targets.map(([slot, pair]) => handles.current.get(slot)!.validate(pair))
    )
    if (checks.some((result) => result.status === 'rejected')) {
      try {
        const chains = new Map<string, Promise<OptionChainResponse>>()
        const alternatives = await Promise.all(
          targets.map(async ([slot, pair], i): Promise<[number, PremiumPair]> => {
            if (checks[i].status === 'fulfilled') return [slot, pair]
            const ce = contractParts(pair.ce),
              pe = contractParts(pair.pe)
            if (!chains.has(ce.expiry)) chains.set(ce.expiry, readChain(ce.expiry))
            const data = await chains.get(ce.expiry)!
            const rows = data.chain.filter((row) => row.ce && row.pe)
            if (!rows.length) throw new Error('No alternatives available')
            const nearest = (strike: number) =>
              [...rows].sort(
                (a, b) =>
                  Math.abs(a.strike - strike) - Math.abs(b.strike - strike) || a.strike - b.strike
              )[0].strike
            return [slot, makePremiumPair(index, ce.expiry, nearest(ce.strike), nearest(pe.strike))]
          })
        )
        if (alive.current) setProposal(alternatives)
      } catch {
        /* Keep the original validation error when alternatives are unavailable. */
      }
      const failed = checks.find((result) => result.status === 'rejected') as PromiseRejectedResult
      throw failed.reason
    }
    setProposal([])
    if (!alive.current) return
    const before = targets.flatMap(([slot]) => {
      const pair = handles.current.get(slot)!.pair()
      return pair ? [[slot, pair] as [number, PremiumPair]] : []
    })
    const result = await Promise.all(
      targets.map(([slot, pair]) => handles.current.get(slot)!.apply(pair))
    )
    if (!alive.current) return
    if (result.some((ok) => !ok)) {
      const restored = await Promise.all(
        before.map(([slot, pair]) => handles.current.get(slot)!.apply(pair))
      )
      for (const [slot] of targets)
        if (!before.some(([old]) => old === slot)) handles.current.get(slot)?.clear()
      throw new Error(
        restored.every(Boolean)
          ? 'A chart failed to load; previous contracts restored.'
          : 'Load and rollback incomplete. Check panel errors before using these charts.'
      )
    }
    if (remember) setUndo(before)
    setExpiry(contractParts(targets[0][1].ce).expiry)
  }
  async function run(action: () => Promise<void>) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setMessage('')
    setProposal([])
    try {
      await action()
    } catch (e) {
      if (alive.current) setMessage(e instanceof Error ? e.message : 'Group update failed')
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  async function readChain(date: string) {
    const result = await optionChainApi.getOptionChain(
      apiKey!,
      index,
      premiumExchange(index),
      date,
      30
    )
    if (result.status !== 'success') throw new Error(result.message ?? 'Unable to load strike list')
    if (alive.current) setChain(result)
    return result
  }
  const slots = () =>
    Array.from({ length: count }, (_, slot) => [slot, handles.current.get(slot)!] as const)
  async function restore() {
    const response = await optionChainApi.getExpiries(apiKey!, index, premiumExchange(index))
    if (response.status !== 'success')
      throw new Error(response.message ?? 'Unable to load expiries')
    const dates = response.data.map(normalizeExpiry)
    const previous = slots()
      .map(([, h]) => h.pair())
      .find(Boolean)
    const date = choosePremiumExpiry(
      previous ? contractParts(previous.ce).expiry : undefined,
      dates
    )
    if (!alive.current) return
    setExpiries(
      dates
        .filter((d) => expiryClose(d) > Date.now())
        .sort((a, b) => expiryClose(a) - expiryClose(b))
    )
    setExpiry(date)
    const targets: Array<[number, PremiumPair]> = []
    let changed = false
    for (const [slot, h] of slots()) {
      const pair = h.pair()
      if (pair) {
        const selected = choosePremiumExpiry(contractParts(pair.ce).expiry, dates)
        changed ||= selected !== contractParts(pair.ce).expiry
        targets.push([slot, shiftPremiumPair(pair, 0, selected)])
      }
    }
    if (targets.length) await transact(targets, false)
    if (changed && alive.current)
      setMessage(
        'Previous expiry ended. Loaded the next available listed expiry; strikes preserved.'
      )
    // A chain failure must not prevent restoring otherwise valid saved contracts.
    try {
      await readChain(date)
    } catch (e) {
      if (!targets.length) throw e
    }
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: A changed layout needs newly mounted slots restored.
  useEffect(() => {
    initialized.current = false
    setUndo([])
    setProposal([])
  }, [count])
  // biome-ignore lint/correctness/useExhaustiveDependencies: Registration revision gates one restore per mounted layout; callbacks read that render's handles.
  useEffect(() => {
    if (!apiKey || handles.current.size < count || initialized.current) return
    initialized.current = true
    void run(restore)
  }, [revision, apiKey, count]) // initialization reads the registered pane handles once

  const shift = (amount: number) =>
    run(async () => {
      const targets = slots()
        .filter(([, h]) => !h.pinned() && h.pair())
        .map(([slot, h]) => [slot, shiftPremiumPair(h.pair()!, amount)] as [number, PremiumPair])
      await transact(targets)
    })
  const centre = () =>
    run(async () => {
      const data = await readChain(expiry)
      if (!Number.isFinite(data.atm_strike) || data.atm_strike <= 0)
        throw new Error('ATM quote unavailable')
      const movable = slots().filter(([, h]) => !h.pinned())
      const pairs = movable.flatMap(([, h]) => (h.pair() ? [h.pair()!] : []))
      const centreStrike = pairs.length
        ? contractParts(pairs[Math.floor(pairs.length / 2)].ce).strike
        : data.atm_strike
      await transact(
        movable.map(([slot, h], offset) => [
          slot,
          h.pair()
            ? shiftPremiumPair(h.pair()!, data.atm_strike - centreStrike)
            : makePremiumPair(
                index,
                expiry,
                data.atm_strike + (offset - Math.floor(movable.length / 2)) * spacing
              ),
        ])
      )
    })
  return {
    register,
    busy,
    message,
    expiry,
    expiries,
    chain,
    spacing,
    setSpacing,
    ready: !!apiKey && handles.current.size >= count,
    shift,
    centre,
    retry: () => run(restore),
    proposal,
    applyProposal: () =>
      run(async () => {
        await transact(proposal)
      }),
    dismissProposal: () => setProposal([]),
    changeExpiry: (date: string) =>
      run(async () => {
        const selected = choosePremiumExpiry(date, expiries)
        const targets = slots()
          .filter(([, h]) => h.pair())
          .map(
            ([slot, h]) => [slot, shiftPremiumPair(h.pair()!, 0, selected)] as [number, PremiumPair]
          )
        if (targets.length) await transact(targets)
        else setExpiry(selected)
        await readChain(selected)
      }),
    undo: undo.length
      ? () =>
          run(async () => {
            await transact(undo, false)
            setUndo([])
          })
      : undefined,
    timeframe: (interval: string) =>
      run(async () => {
        if (slots().some(([, h]) => !h.supports(interval)))
          throw new Error(`A panel does not support ${interval}. No timeframes changed.`)
        const accepted = slots().map(([, h]) => h.interval(interval))
        if (accepted.some((ok) => !ok))
          throw new Error(
            'A chart type rejected the interval. Check the affected panel before continuing.'
          )
      }),
  }
}

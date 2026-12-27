import { Minus, Plus } from 'lucide-react'
import { useEffect, useInsertionEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  type ListedOptionChainResponse,
  normalizeExpiryCode,
  type ResolvedLegMarket,
  resolveOptionContract,
} from '@/lib/strategyContracts'
import { strikeMoneyness } from '@/lib/strategyMath'
import { cn } from '@/lib/utils'
import type { OptionStrike } from '@/types/option-chain'
import { MICRO_LABEL, moneynessTagClass, RULE, SEGMENT_TRACK, segmentClass } from './tags'

export type LegDraftSegment = 'OPTION' | 'FUTURE'
export type LegDraftSide = 'BUY' | 'SELL'
export type LegDraftType = 'CE' | 'PE'

export interface LegDraft {
  segment: LegDraftSegment
  side: LegDraftSide
  expiry: string
  strike?: number
  optionType?: LegDraftType
  lots: number
  price: number
  iv: number
  symbol: string
  exchange: string
  expiryTs: number | null
  lotSize: number
  tickSize: number
  contractValid: true
  marketPrice: number
  referenceUnderlying: number
  forwardPrice: number | null
  greeks: ResolvedLegMarket['greeks']
}

export type ResolveLegContract = (
  expiry: string,
  segment: LegDraftSegment,
  strike?: number,
  optionType?: LegDraftType
) => Promise<ResolvedLegMarket | null>

export type ResolveOptionChain = (expiry: string) => Promise<ListedOptionChainResponse | null>

export interface ManualLegBuilderProps {
  expiries: string[]
  futureExpiries: string[]
  chain: OptionStrike[] | null
  /** Current live chain, used only to refresh an already-resolved matching option in place. */
  liveChain: ListedOptionChainResponse | null
  selectedExpiry: string
  atmStrike: number | null
  /** Common strike increment (e.g. 50 for NIFTY) — drives moneyness step labels. */
  strikeStep?: number
  resolveContract: ResolveLegContract
  resolveOptionChain?: ResolveOptionChain
  onAdd: (draft: LegDraft) => void
}

function FieldLabel({ children }: { children: React.ReactNode }) {
  return (
    <span className={cn(MICRO_LABEL, 'flex h-4 items-center justify-between')}>{children}</span>
  )
}

/** The chosen expiry when the list offers it, else the list's first, else none. */
function offeredExpiry(available: string[], expiry: string): string {
  if (available.length === 0) return ''
  return available.includes(expiry) ? expiry : available[0]
}

/**
 * A live tick's fresh market data for the option already resolved, or null
 * when the tick does not describe that same contract.
 */
function liveRefresh(
  resolved: ResolvedLegMarket | null,
  liveChain: ListedOptionChainResponse | null,
  segment: LegDraftSegment,
  expiry: string,
  optionType: LegDraftType,
  strike: number | undefined
): ResolvedLegMarket | null {
  if (
    resolved === null ||
    segment !== 'OPTION' ||
    strike === undefined ||
    liveChain?.status !== 'success' ||
    normalizeExpiryCode(liveChain.expiry_date) !== normalizeExpiryCode(expiry)
  ) {
    return null
  }
  const refreshed = resolveOptionContract(liveChain, optionType, strike)
  if (
    refreshed === null ||
    resolved.symbol !== refreshed.symbol ||
    resolved.exchange !== refreshed.exchange ||
    normalizeExpiryCode(resolved.expiry) !== normalizeExpiryCode(refreshed.expiry)
  ) {
    return null
  }
  return refreshed
}

export function ManualLegBuilder({
  expiries,
  futureExpiries,
  chain,
  liveChain,
  selectedExpiry,
  atmStrike,
  strikeStep = 0,
  resolveContract,
  resolveOptionChain,
  onAdd,
}: ManualLegBuilderProps) {
  const [segment, setSegment] = useState<LegDraftSegment>('OPTION')
  const [side, setSide] = useState<LegDraftSide>('BUY')
  const [expiry, setExpiry] = useState<string>(selectedExpiry)
  const [optionType, setOptionType] = useState<LegDraftType>('CE')
  const [strike, setStrike] = useState<number | undefined>(undefined)
  const [lots, setLots] = useState(1)
  const [resolvedContract, setResolvedContract] = useState<ResolvedLegMarket | null>(null)
  const [contractError, setContractError] = useState<string | null>(null)
  const [isResolving, setIsResolving] = useState(false)
  const [resolvedOptionChain, setResolvedOptionChain] = useState<ListedOptionChainResponse | null>(
    null
  )
  const [isChainResolving, setIsChainResolving] = useState(false)
  const [chainError, setChainError] = useState<string | null>(null)
  const resolveGenerationRef = useRef(0)
  const chainGenerationRef = useRef(0)
  const liveChainRef = useRef(liveChain)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    liveChainRef.current = liveChain
  })
  const liveChainIdentity = liveChain
    ? `${liveChain.status}:${normalizeExpiryCode(liveChain.expiry_date)}`
    : ''

  const availableExpiries = segment === 'FUTURE' ? futureExpiries : expiries

  // An expiry the current list does not offer moves to the list's first, or to
  // none. Corrected during render rather than in an effect, so the stale expiry
  // is never committed and nothing downstream runs for it. It converges: the
  // corrected value is always one the list accepts.
  const validExpiry = offeredExpiry(availableExpiries, expiry)
  if (validExpiry !== expiry) setExpiry(validExpiry)

  useEffect(() => {
    const generation = ++chainGenerationRef.current
    setChainError(null)
    if (segment !== 'OPTION' || !expiry || !resolveOptionChain) {
      setResolvedOptionChain(null)
      setIsChainResolving(false)
      return
    }
    const currentLiveChain = liveChainRef.current
    if (
      liveChainIdentity === `success:${normalizeExpiryCode(expiry)}` &&
      currentLiveChain?.status === 'success' &&
      normalizeExpiryCode(currentLiveChain.expiry_date) === normalizeExpiryCode(expiry)
    ) {
      setResolvedOptionChain(currentLiveChain)
      setIsChainResolving(false)
      return
    }

    setResolvedOptionChain(null)
    setIsChainResolving(true)
    void resolveOptionChain(expiry)
      .then((response) => {
        if (generation !== chainGenerationRef.current) return
        if (
          response === null ||
          normalizeExpiryCode(response.expiry_date) !== normalizeExpiryCode(expiry)
        ) {
          setChainError('Option chain is not available for this expiry')
          return
        }
        setResolvedOptionChain(response)
      })
      .catch(() => {
        if (generation === chainGenerationRef.current) {
          setChainError('Unable to load strikes for this expiry')
        }
      })
      .finally(() => {
        if (generation === chainGenerationRef.current) setIsChainResolving(false)
      })
  }, [expiry, liveChainIdentity, resolveOptionChain, segment])

  const matchingResolvedChain =
    resolvedOptionChain &&
    normalizeExpiryCode(resolvedOptionChain.expiry_date) === normalizeExpiryCode(expiry)
      ? resolvedOptionChain
      : null
  const matchingLiveChain =
    liveChain && normalizeExpiryCode(liveChain.expiry_date) === normalizeExpiryCode(expiry)
      ? liveChain
      : null
  const selectedChain = matchingLiveChain ?? matchingResolvedChain
  const selectionStrikes =
    selectedChain?.chain ??
    (!resolveOptionChain || normalizeExpiryCode(expiry) === normalizeExpiryCode(selectedExpiry)
      ? chain
      : null)
  const selectionAtmStrike = selectedChain?.atm_strike ?? atmStrike
  const hasListedSelection =
    strike !== undefined && Boolean(selectionStrikes?.some((item) => item.strike === strike))

  useEffect(() => {
    if (selectionAtmStrike === null || !selectionStrikes) return
    const strikeInChain =
      strike !== undefined && selectionStrikes.some((item) => item.strike === strike)
    if (!strikeInChain) setStrike(selectionAtmStrike)
  }, [selectionAtmStrike, selectionStrikes, strike])

  const strikeOptions = useMemo(() => {
    if (!selectionStrikes) return []
    return selectionStrikes.map((item) => item.strike)
  }, [selectionStrikes])

  useEffect(() => {
    const generation = ++resolveGenerationRef.current
    setResolvedContract(null)
    setContractError(null)

    const hasSelection =
      Boolean(expiry) &&
      availableExpiries.includes(expiry) &&
      (segment === 'FUTURE' || hasListedSelection)
    if (!hasSelection) {
      setIsResolving(false)
      return
    }

    setIsResolving(true)
    void resolveContract(expiry, segment, strike, segment === 'OPTION' ? optionType : undefined)
      .then((contract) => {
        if (generation !== resolveGenerationRef.current) return
        if (contract === null) {
          setContractError('Contract is not listed for this selection')
          return
        }
        setResolvedContract(contract)
      })
      .catch(() => {
        if (generation === resolveGenerationRef.current) {
          setContractError('Unable to resolve this contract')
        }
      })
      .finally(() => {
        if (generation === resolveGenerationRef.current) setIsResolving(false)
      })
  }, [availableExpiries, expiry, hasListedSelection, optionType, resolveContract, segment, strike])

  // Selection changes belong to the async resolver above. Live ticks are a
  // different state transition: refresh only an already-resolved option whose
  // canonical identity still matches, without clearing it, incrementing the
  // resolver generation, or issuing another request. Far expiries and futures
  // deliberately ignore active-chain ticks.
  //
  // Applied during render when a new tick arrives, rather than in an effect
  // after it has been drawn. A selection change needs nothing here: the
  // resolver clears the contract and resolves the new one.
  const [tickedChain, setTickedChain] = useState(liveChain)
  if (liveChain !== tickedChain) {
    setTickedChain(liveChain)
    const refreshed = liveRefresh(resolvedContract, liveChain, segment, expiry, optionType, strike)
    if (refreshed !== null) setResolvedContract(refreshed)
  }

  const canAdd = Boolean(
    resolvedContract && !isResolving && !isChainResolving && !chainError && lots > 0
  )
  const contractErrorId = 'manual-leg-contract-error'

  const handleAdd = () => {
    if (!canAdd) return
    if (!resolvedContract) return
    onAdd({
      segment,
      side,
      expiry,
      strike: segment === 'OPTION' ? strike : undefined,
      optionType: segment === 'OPTION' ? optionType : undefined,
      lots,
      price: resolvedContract.marketPrice,
      iv: resolvedContract.iv,
      symbol: resolvedContract.symbol,
      exchange: resolvedContract.exchange,
      expiryTs: resolvedContract.expiryTs,
      lotSize: resolvedContract.lotSize,
      tickSize: resolvedContract.tickSize,
      contractValid: resolvedContract.contractValid,
      marketPrice: resolvedContract.marketPrice,
      referenceUnderlying: resolvedContract.referenceUnderlying,
      forwardPrice: resolvedContract.forwardPrice,
      greeks: resolvedContract.greeks,
    })
  }

  const currentMoneyness = strikeMoneyness(strike, selectionAtmStrike, strikeStep, optionType)

  return (
    <div className="flex min-w-0 max-w-full flex-col">
      {/* Header: title, and the resolved contract's LTP. */}
      <div className="flex h-10 shrink-0 items-center justify-between gap-3 px-4">
        <h3 className="text-sm leading-5 font-semibold text-foreground">Add a Position</h3>
        {resolvedContract && (
          <span className="flex items-center gap-1.5 text-xs text-text-2">
            <span aria-hidden="true" className="size-1.5 rounded-full bg-profit" />
            LTP
            <span className="font-mono text-foreground tabular-nums">
              ₹{resolvedContract.marketPrice.toFixed(2)}
            </span>
          </span>
        )}
      </div>
      <p className="px-4 pb-2 text-xs text-text-3">
        Build legs manually with custom strike, expiry and side
      </p>

      {/* Fields: two columns of three. */}
      <div className="grid grid-cols-2 gap-x-3 gap-y-2.5 px-4 pb-3">
        {/* Segment */}
        <div className="flex min-w-0 flex-col gap-1">
          <FieldLabel>Segment</FieldLabel>
          <Select value={segment} onValueChange={(v) => setSegment(v as LegDraftSegment)}>
            <SelectTrigger
              aria-label="Segment"
              aria-invalid={contractError !== null}
              aria-describedby={contractError ? contractErrorId : undefined}
              className="data-[size=default]:h-11 md:data-[size=default]:h-8"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="OPTION">Options</SelectItem>
              <SelectItem value="FUTURE">Futures</SelectItem>
            </SelectContent>
          </Select>
        </div>

        {/* Expiry */}
        <div className="flex min-w-0 flex-col gap-1">
          <FieldLabel>Expiry</FieldLabel>
          <Select value={expiry} onValueChange={setExpiry}>
            <SelectTrigger
              aria-label="Expiry"
              aria-invalid={contractError !== null}
              aria-describedby={contractError ? contractErrorId : undefined}
              className="data-[size=default]:h-11 font-mono md:data-[size=default]:h-8"
            >
              <SelectValue placeholder={availableExpiries.length === 0 ? 'None' : 'Select'} />
            </SelectTrigger>
            <SelectContent>
              {availableExpiries.map((ex) => (
                <SelectItem key={ex} value={ex} className="font-mono">
                  {ex}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {segment === 'OPTION' && (
          <>
            {/* Strike + inline moneyness */}
            <div className="flex min-w-0 flex-col gap-1">
              <FieldLabel>
                Strike
                {currentMoneyness && (
                  <span className={moneynessTagClass(currentMoneyness.kind)}>
                    {currentMoneyness.label}
                  </span>
                )}
              </FieldLabel>
              <Select
                value={strike !== undefined ? String(strike) : ''}
                onValueChange={(v) => setStrike(Number(v))}
              >
                {/* The field label already carries the chosen strike's moneyness tag, so
                    the trigger shows the strike alone and the tag is never clipped. */}
                <SelectTrigger
                  aria-label="Strike"
                  aria-invalid={contractError !== null}
                  aria-describedby={contractError ? contractErrorId : undefined}
                  className="data-[size=default]:h-11 font-mono tabular-nums md:data-[size=default]:h-8 [&_[data-slot=select-value]>span+span]:hidden"
                >
                  <SelectValue placeholder="Select" />
                </SelectTrigger>
                <SelectContent>
                  {strikeOptions.map((s) => {
                    const m = strikeMoneyness(s, selectionAtmStrike, strikeStep, optionType)
                    return (
                      <SelectItem key={s} value={String(s)}>
                        <span className="font-mono tabular-nums">{s}</span>
                        {m && (
                          <span className={cn(moneynessTagClass(m.kind), 'ml-2')}>{m.label}</span>
                        )}
                      </SelectItem>
                    )
                  })}
                </SelectContent>
              </Select>
            </div>

            {/* CE / PE */}
            <div className="flex min-w-0 flex-col gap-1">
              <FieldLabel>Type</FieldLabel>
              <fieldset
                aria-label="Option type"
                aria-describedby={contractError ? contractErrorId : undefined}
                className={SEGMENT_TRACK}
              >
                <button
                  type="button"
                  onClick={() => setOptionType('CE')}
                  aria-pressed={optionType === 'CE'}
                  className={segmentClass(optionType === 'CE', true)}
                >
                  CE
                </button>
                <button
                  type="button"
                  onClick={() => setOptionType('PE')}
                  aria-pressed={optionType === 'PE'}
                  className={segmentClass(optionType === 'PE', true)}
                >
                  PE
                </button>
              </fieldset>
            </div>
          </>
        )}

        {/* Buy / Sell */}
        <div className="flex min-w-0 flex-col gap-1">
          <FieldLabel>Side</FieldLabel>
          <fieldset aria-label="Trade side" className={SEGMENT_TRACK}>
            <button
              type="button"
              onClick={() => setSide('BUY')}
              aria-pressed={side === 'BUY'}
              className={segmentClass(side === 'BUY')}
            >
              Buy
            </button>
            <button
              type="button"
              onClick={() => setSide('SELL')}
              aria-pressed={side === 'SELL'}
              className={segmentClass(side === 'SELL')}
            >
              Sell
            </button>
          </fieldset>
        </div>

        {/* Lot Qty */}
        <div className="flex min-w-0 flex-col gap-1">
          <FieldLabel>Lot Qty</FieldLabel>
          <div className="inline-flex h-11 w-full min-w-0 items-center overflow-hidden rounded-md border border-edge bg-raised md:h-8">
            <button
              type="button"
              onClick={() => setLots(Math.max(1, lots - 1))}
              className="flex h-full w-11 shrink-0 items-center justify-center text-text-2 outline-none hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:w-8"
              aria-label="Decrease lots"
            >
              <Minus className="size-3.5" />
            </button>
            <input
              type="number"
              aria-label="Position lot quantity"
              min={1}
              value={lots}
              onChange={(e) => setLots(Math.max(1, Number(e.target.value) || 1))}
              className="h-full w-full min-w-0 bg-transparent text-center font-mono text-base text-foreground tabular-nums outline-none [appearance:textfield] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:text-sm [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
            />
            <button
              type="button"
              onClick={() => setLots(lots + 1)}
              className="flex h-full w-11 shrink-0 items-center justify-center text-text-2 outline-none hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:w-8"
              aria-label="Increase lots"
            >
              <Plus className="size-3.5" />
            </button>
          </div>
        </div>

        {/* Add: its colour and label follow the chosen side, so the hue means the side. */}
        <Button
          variant={side === 'BUY' ? 'buy' : 'sell'}
          onClick={handleAdd}
          disabled={!canAdd}
          className="col-span-2 mt-0.5 h-11 w-full md:h-8"
        >
          <Plus className="size-4" />
          {side === 'BUY' ? 'Add Buy' : 'Add Sell'}{' '}
          <span className="font-mono tabular-nums">
            {side === 'BUY' ? '+' : '-'}
            {lots}x
          </span>
        </Button>
      </div>

      {(isResolving || isChainResolving || contractError || chainError) && (
        <div
          id={contractError || chainError ? contractErrorId : undefined}
          className={cn(
            'border-t px-4 py-2 text-xs',
            RULE,
            contractError || chainError ? 'text-loss' : 'text-text-2'
          )}
          role={contractError || chainError ? 'alert' : 'status'}
        >
          {contractError ??
            chainError ??
            (isChainResolving ? 'Loading expiry strikes…' : 'Resolving listed contract…')}
        </div>
      )}

      {/* The resolved contract. */}
      {resolvedContract && (
        <div className="px-4 pb-3 font-mono text-xs text-text-2">{resolvedContract.symbol}</div>
      )}
    </div>
  )
}

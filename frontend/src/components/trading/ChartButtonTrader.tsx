import type React from 'react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { tradingApi } from '@/api/trading'
import type { SymbolView, TraderLineHandle, TradingTerminal } from '@/lib/trading/terminal'
import { isWorking } from './dock/blotter'
import type { ChartOrderBridgeRef } from './dock/chartOrderBridge'
import { resolveLotSize, roundToStep, say } from './tradingChartUtils'

type Direction = 'NONE' | 'LONG' | 'SHORT'
type ArmedLabel = 'ENT' | 'TGT' | 'SL' | null
type ProductCode = 'MIS' | 'NRML' | 'CNC'
type OrderSide = 'BUY' | 'SELL'
type PriceType = 'LIMIT' | 'SL' | 'SL-M' | 'MARKET'

interface PendingTrigger {
  side: OrderSide
  mode: 'LIMIT' | 'SL'
  price: number
}

export interface ChartButtonTraderProps {
  sym: SymbolView | null
  ltp: number
  wsState: string
  terminalRef: React.RefObject<TradingTerminal | null>
  chartContainerRef: React.RefObject<HTMLDivElement | null>
  orderBridge?: ChartOrderBridgeRef | null
  interactionBlocked?: boolean
}

export function ChartButtonTrader({
  sym,
  ltp,
  wsState,
  terminalRef,
  chartContainerRef,
  orderBridge,
  interactionBlocked = false,
}: ChartButtonTraderProps) {
  const symbol = sym?.symbol ?? ''
  const exchange = sym?.exchange ?? ''

  const [tgtPoints, setTgtPoints] = useState<number>(40)
  const [slPoints, setSlPoints] = useState<number>(20)
  const [buffer, setBuffer] = useState<number>(1)
  const [step, setStep] = useState<number>(0.5)
  const [prd, setPrd] = useState<ProductCode>('MIS')
  const [voiceEnabled, setVoiceEnabled] = useState<boolean>(true)

  useEffect(() => {
    if (sym?.tick && sym.tick > 0) setStep(sym.tick)
    if (sym?.product === 'MIS' || sym?.product === 'NRML' || sym?.product === 'CNC') {
      setPrd(sym.product)
    }
  }, [sym?.symbol, sym?.tick, sym?.product])

  const baseLotSize = resolveLotSize(symbol, sym?.lotsize)
  const [lotsBySymbol, setLotsBySymbol] = useState<Record<string, number>>({})
  const lots = lotsBySymbol[symbol] || 1
  const orderQty = lots * baseLotSize

  const [direction, setDirection] = useState<Direction>('NONE')
  const [armedLabel, setArmedLabel] = useState<ArmedLabel>(null)
  const [entryPrice, setEntryPrice] = useState<number>(0)
  const [targetPrice, setTargetPrice] = useState<number>(0)
  const [stopPrice, setStopPrice] = useState<number>(0)
  const [pendingTrigger, setPendingTrigger] = useState<PendingTrigger | null>(null)
  const [statusMsg, setStatusMsg] = useState<string>('Ready')
  const [qtOpen, setQtOpen] = useState<boolean>(false)
  const [, setBookTick] = useState<number>(0)

  const [qtForm, setQtForm] = useState<{
    action: OrderSide
    pricetype: PriceType
    product: ProductCode
    quantity: number
    price: number
    trigger_price: number
  }>({
    action: 'BUY',
    pricetype: 'LIMIT',
    product: 'MIS',
    quantity: orderQty,
    price: 0,
    trigger_price: 0,
  })

  useEffect(() => {
    const id = setInterval(() => setBookTick((t) => (t + 1) % 10000), 400)
    return () => clearInterval(id)
  }, [])

  const book = orderBridge?.current?.book()
  const symPositions = (book?.positions ?? []).filter((p) => p.symbol === symbol)
  const netPos = symPositions.reduce((acc, p) => acc + Number(p.quantity || 0), 0)
  const avgPrice = Number(symPositions[0]?.average_price || 0)
  const m2m = symPositions.reduce((acc, p) => acc + Number(p.pnl || 0), 0)

  const symOrders = (book?.orders ?? []).filter((o) => o.symbol === symbol)
  const workingOrders = symOrders.filter((o) => isWorking(o.order_status))
  const pendingQty = workingOrders.reduce((acc, o) => acc + Number(o.quantity || 0), 0)
  const latestStatus = symOrders[0]?.order_status?.toUpperCase() || 'IDLE'

  const hasLines = entryPrice > 0 || targetPrice > 0 || stopPrice > 0
  const prevPosRef = useRef<number>(netPos)
  const prevSymbolRef = useRef<string>(symbol)
  const linesRef = useRef<{
    ent: TraderLineHandle | null
    tgt: TraderLineHandle | null
    sl: TraderLineHandle | null
  }>({
    ent: null,
    tgt: null,
    sl: null,
  })

  const refreshBooks = useCallback(() => {
    setTimeout(() => orderBridge?.current?.actions.refresh(), 450)
  }, [orderBridge])

  const disarmTrade = useCallback(() => {
    setDirection('NONE')
    setEntryPrice(0)
    setPendingTrigger(null)
  }, [])

  const resetTrade = useCallback(() => {
    setDirection('NONE')
    setArmedLabel(null)
    setEntryPrice(0)
    setTargetPrice(0)
    setStopPrice(0)
    setPendingTrigger(null)
  }, [])

  // Symbol switch guard
  useEffect(() => {
    if (prevSymbolRef.current && prevSymbolRef.current !== symbol) {
      if (netPos !== 0) {
        disarmTrade()
        setArmedLabel(null)
        setStatusMsg(`Trade exists in ${symbol}`)
      } else {
        resetTrade()
        setStatusMsg('Ready')
      }
    }
    prevSymbolRef.current = symbol
  }, [symbol, netPos, disarmTrade, resetTrade])

  // Draw / remove short ~10-bar ENT, TGT, SL lines with badge left of axis & price in axis
  useEffect(() => {
    const term = terminalRef.current
    if (!term) return

    const clear = (k: 'ent' | 'tgt' | 'sl') => {
      if (linesRef.current[k]) {
        term.removeTraderPriceLine(linesRef.current[k])
        linesRef.current[k] = null
      }
    }

    clear('ent')
    if (entryPrice > 0) {
      linesRef.current.ent = term.addTraderPriceLine({
        id: 'trader-ent',
        price: entryPrice,
        color: '#ffc800',
        armedColor: '#d946ef',
        title: 'EN',
        armed: armedLabel === 'ENT',
      })
    }

    clear('tgt')
    if (targetPrice > 0) {
      linesRef.current.tgt = term.addTraderPriceLine({
        id: 'trader-tgt',
        price: targetPrice,
        color: '#22c55e',
        armedColor: '#06b6d4',
        title: 'TG',
        armed: armedLabel === 'TGT',
      })
    }

    clear('sl')
    if (stopPrice > 0) {
      linesRef.current.sl = term.addTraderPriceLine({
        id: 'trader-sl',
        price: stopPrice,
        color: '#ef4444',
        armedColor: '#f97316',
        title: 'SL',
        armed: armedLabel === 'SL',
      })
    }

    return () => {
      clear('ent')
      clear('tgt')
      clear('sl')
    }
  }, [terminalRef, entryPrice, targetPrice, stopPrice, armedLabel])

  // Click handler: hit-tests EN/TG/SL badge on canvas first, then places/moves armed line
  useEffect(() => {
    const term = terminalRef.current
    const host = chartContainerRef.current
    if (!term || !host || !symbol || interactionBlocked) return
    if (direction === 'NONE' && !hasLines) return

    const listener = (ev: MouseEvent) => {
      if (ev.button !== 0) return
      const rect = host.getBoundingClientRect()
      const localX = ev.clientX - rect.left
      const localY = ev.clientY - rect.top

      // 1. Direct click on EN / TG / SL badge pill on the chart -> toggle arm & color
      if (linesRef.current.ent?.hitTest(localX, localY)) {
        const next = armedLabel === 'ENT' ? null : 'ENT'
        setArmedLabel(next)
        say(next ? 'Entry armed' : 'Entry disarmed', voiceEnabled)
        setStatusMsg(next ? 'Entry armed (click new level)' : 'Entry disarmed')
        return
      }
      if (linesRef.current.tgt?.hitTest(localX, localY)) {
        const next = armedLabel === 'TGT' ? null : 'TGT'
        setArmedLabel(next)
        say(next ? 'Target armed' : 'Target disarmed', voiceEnabled)
        setStatusMsg(next ? 'Target armed (click new level)' : 'Target disarmed')
        return
      }
      if (linesRef.current.sl?.hitTest(localX, localY)) {
        const next = armedLabel === 'SL' ? null : 'SL'
        setArmedLabel(next)
        say(next ? 'Stop armed' : 'Stop disarmed', voiceEnabled)
        setStatusMsg(next ? 'Stop armed (click new level)' : 'Stop disarmed')
        return
      }

      // 2. Otherwise, convert Y click to price and move/place the armed level
      const rawPrice = term.pixelYToPrice(localY)
      if (rawPrice === null || !Number.isFinite(rawPrice)) return
      const clickedPrice = roundToStep(rawPrice, step)
      if (!clickedPrice || clickedPrice <= 0) return

      if (hasLines) {
        if (!armedLabel) return
        if (armedLabel === 'ENT') {
          setEntryPrice(clickedPrice)
          const side: OrderSide = direction === 'LONG' ? 'BUY' : 'SELL'
          const mode =
            side === 'BUY'
              ? clickedPrice <= ltp
                ? 'LIMIT'
                : 'SL'
              : clickedPrice >= ltp
                ? 'LIMIT'
                : 'SL'
          setPendingTrigger({ side, mode, price: clickedPrice })
          setStatusMsg(`Entry -> ${clickedPrice}`)
        } else if (armedLabel === 'TGT') {
          if ((netPos > 0 && clickedPrice <= avgPrice) || (netPos < 0 && clickedPrice >= avgPrice)) {
            setStatusMsg('Invalid target')
            return
          }
          setTargetPrice(clickedPrice)
          setStatusMsg(`Target -> ${clickedPrice}`)
        } else if (armedLabel === 'SL') {
          if ((netPos > 0 && clickedPrice >= avgPrice) || (netPos < 0 && clickedPrice <= avgPrice)) {
            setStatusMsg('Invalid stop')
            return
          }
          setStopPrice(clickedPrice)
          setStatusMsg(`Stop -> ${clickedPrice}`)
        }
        setArmedLabel(null)
        return
      }

      const refLtp = ltp > 0 ? ltp : clickedPrice
      if (direction === 'LONG') {
        setEntryPrice(clickedPrice)
        setPendingTrigger({
          side: 'BUY',
          mode: clickedPrice <= refLtp ? 'LIMIT' : 'SL',
          price: clickedPrice,
        })
        setStatusMsg(`LONG Entry @ ${clickedPrice}`)
      } else if (direction === 'SHORT') {
        setEntryPrice(clickedPrice)
        setPendingTrigger({
          side: 'SELL',
          mode: clickedPrice >= refLtp ? 'LIMIT' : 'SL',
          price: clickedPrice,
        })
        setStatusMsg(`SHORT Entry @ ${clickedPrice}`)
      }
    }

    host.addEventListener('click', listener)
    return () => host.removeEventListener('click', listener)
  }, [
    terminalRef,
    chartContainerRef,
    symbol,
    interactionBlocked,
    step,
    hasLines,
    armedLabel,
    direction,
    ltp,
    netPos,
    avgPrice,
    voiceEnabled,
  ])

  // Tick-driven triggers, auto TGT/SL & exits
  useEffect(() => {
    const term = terminalRef.current
    if (!term || !symbol || !exchange || !ltp || ltp <= 0 || interactionBlocked) return

    if (pendingTrigger && entryPrice > 0) {
      const { side, mode, price: ent } = pendingTrigger
      const hit =
        (side === 'BUY' && mode === 'LIMIT' && ltp <= ent) ||
        (side === 'BUY' && mode === 'SL' && ltp >= ent) ||
        (side === 'SELL' && mode === 'LIMIT' && ltp >= ent) ||
        (side === 'SELL' && mode === 'SL' && ltp <= ent)

      if (hit) {
        disarmTrade()
        const isSl = mode === 'SL'
        const orderPrice =
          side === 'BUY'
            ? roundToStep(ent + (isSl ? 2 : 1) * buffer, step)
            : roundToStep(ent - (isSl ? 2 : 1) * buffer, step)

        term
          .placeTicket({
            symbol,
            exchange,
            action: side,
            pricetype: isSl ? 'SL' : 'LIMIT',
            product: prd,
            quantity: orderQty,
            price: orderPrice,
            trigger_price: isSl ? ent : 0,
          })
          .then(() => {
            say(`${side === 'BUY' ? 'Buy' : 'Sell'} order sent`, voiceEnabled)
            setStatusMsg(`${side} triggered @ ${orderPrice}`)
            refreshBooks()
          })
          .catch((e: Error) => {
            say(`${side === 'BUY' ? 'Buy' : 'Sell'} failed`, voiceEnabled)
            setStatusMsg(e.message)
          })
      }
    }

    if (netPos !== 0 && targetPrice === 0 && stopPrice === 0) {
      const isBuy = netPos > 0
      const base = avgPrice > 0 ? avgPrice : ltp
      setTargetPrice(roundToStep(isBuy ? base + tgtPoints : base - tgtPoints, step))
      setStopPrice(roundToStep(isBuy ? base - slPoints : base + slPoints, step))
      setEntryPrice(0)
      setPendingTrigger(null)
    }

    if (netPos === 0 && prevPosRef.current !== 0) {
      resetTrade()
      setStatusMsg('Position Closed')
    }
    prevPosRef.current = netPos

    if (netPos !== 0) {
      const isBuy = netPos > 0
      const exitQty = Math.abs(netPos)
      const exitSide: OrderSide = isBuy ? 'SELL' : 'BUY'

      if (targetPrice > 0 && ((isBuy && ltp >= targetPrice) || (!isBuy && ltp <= targetPrice))) {
        const tgt = targetPrice
        setTargetPrice(0)
        setStopPrice(0)
        const exitPrice = roundToStep(tgt + (isBuy ? -1 : 1) * buffer, step)
        term
          .placeTicket({
            symbol,
            exchange,
            action: exitSide,
            pricetype: 'LIMIT',
            product: prd,
            quantity: exitQty,
            price: exitPrice,
          })
          .then(() => {
            say('Target hit', voiceEnabled)
            setStatusMsg(`Target Hit @ ${exitPrice}`)
            refreshBooks()
          })
          .catch((e: Error) => setStatusMsg(e.message))
      } else if (stopPrice > 0 && ((isBuy && ltp <= stopPrice) || (!isBuy && ltp >= stopPrice))) {
        const sl = stopPrice
        setTargetPrice(0)
        setStopPrice(0)
        const exitPrice = roundToStep(sl + (isBuy ? -2 : 2) * buffer, step)
        term
          .placeTicket({
            symbol,
            exchange,
            action: exitSide,
            pricetype: 'SL',
            product: prd,
            quantity: exitQty,
            price: exitPrice,
            trigger_price: sl,
          })
          .then(() => {
            say('Stop hit', voiceEnabled)
            setStatusMsg(`Stop Hit @ ${exitPrice}`)
            refreshBooks()
          })
          .catch((e: Error) => setStatusMsg(e.message))
      }
    }
  }, [
    terminalRef,
    symbol,
    exchange,
    ltp,
    interactionBlocked,
    pendingTrigger,
    entryPrice,
    netPos,
    avgPrice,
    targetPrice,
    stopPrice,
    tgtPoints,
    slPoints,
    buffer,
    step,
    prd,
    orderQty,
    voiceEnabled,
    disarmTrade,
    resetTrade,
    refreshBooks,
  ])

  const handleBuy = async () => {
    if (armedLabel || !terminalRef.current || !symbol) return
    const price = roundToStep(ltp + buffer, step)
    try {
      await terminalRef.current.placeTicket({
        symbol,
        exchange,
        action: 'BUY',
        pricetype: 'LIMIT',
        product: prd,
        quantity: orderQty,
        price,
      })
      say('Buy order sent', voiceEnabled)
      setStatusMsg(`BUY ${orderQty} @ ${price}`)
      refreshBooks()
    } catch (e) {
      say('Buy failed', voiceEnabled)
      setStatusMsg((e as Error).message)
    }
  }

  const handleSell = async () => {
    if (armedLabel || !terminalRef.current || !symbol) return
    const price = roundToStep(ltp - buffer, step)
    try {
      await terminalRef.current.placeTicket({
        symbol,
        exchange,
        action: 'SELL',
        pricetype: 'LIMIT',
        product: prd,
        quantity: orderQty,
        price,
      })
      say('Sell order sent', voiceEnabled)
      setStatusMsg(`SELL ${orderQty} @ ${price}`)
      refreshBooks()
    } catch (e) {
      say('Sell failed', voiceEnabled)
      setStatusMsg((e as Error).message)
    }
  }

  const handleLongBtn = () => {
    if (pendingQty !== 0) return
    if (direction === 'LONG' && !hasLines) {
      setDirection('NONE')
      say('LONG disarmed', voiceEnabled)
    } else if (!hasLines) {
      setDirection('LONG')
      say('LONG armed', voiceEnabled)
    } else if (direction === 'LONG') {
      resetTrade()
      say('LONG cleared', voiceEnabled)
    }
  }

  const handleShortBtn = () => {
    if (pendingQty !== 0) return
    if (direction === 'SHORT' && !hasLines) {
      setDirection('NONE')
      say('SHORT disarmed', voiceEnabled)
    } else if (!hasLines) {
      setDirection('SHORT')
      say('SHORT armed', voiceEnabled)
    } else if (direction === 'SHORT') {
      resetTrade()
      say('SHORT cleared', voiceEnabled)
    }
  }

  const handleSquareOff = async () => {
    if (armedLabel || !terminalRef.current || !symbol) return
    if (netPos === 0) {
      say('No position', voiceEnabled)
      setStatusMsg('No open position')
      return
    }
    if (buffer <= 0) {
      say('Squareoff failed', voiceEnabled)
      setStatusMsg('Set Buffer First')
      return
    }
    const roundedLtp = roundToStep(ltp, step)
    const exitAction: OrderSide = netPos > 0 ? 'SELL' : 'BUY'
    const limitPrice =
      netPos > 0
        ? roundToStep(roundedLtp - buffer * 2, step)
        : roundToStep(roundedLtp + buffer * 2, step)

    try {
      await terminalRef.current.placeTicket({
        symbol,
        exchange,
        action: exitAction,
        pricetype: 'LIMIT',
        product: prd,
        quantity: Math.abs(netPos),
        price: limitPrice,
      })
      say('Squareoff sent', voiceEnabled)
      setStatusMsg(`Squareoff ${exitAction} @ ${limitPrice}`)
      refreshBooks()
    } catch (e) {
      say('Squareoff failed', voiceEnabled)
      setStatusMsg((e as Error).message)
    }
  }

  const handleCancelAll = async () => {
    if (armedLabel) return
    try {
      await tradingApi.cancelAllOrders()
      say('Cancel sent', voiceEnabled)
      setStatusMsg('All Orders Canceled')
      refreshBooks()
    } catch (e) {
      say('Cancel failed', voiceEnabled)
      setStatusMsg((e as Error).message)
    }
  }

  const handleModify = async () => {
    const openOrd = workingOrders[0]
    if (!openOrd) {
      say('Modify failed', voiceEnabled)
      setStatusMsg('No working order to modify')
      return
    }
    const targetModPrice = entryPrice > 0 ? entryPrice : stopPrice > 0 ? stopPrice : targetPrice
    if (!targetModPrice) {
      say('Modify failed', voiceEnabled)
      setStatusMsg('Set a line price first')
      return
    }
    try {
      await tradingApi.modifyOrder(openOrd.orderid, {
        symbol,
        exchange,
        action: openOrd.action,
        product: openOrd.product || prd,
        pricetype: openOrd.pricetype,
        quantity: Number(openOrd.quantity),
        price: targetModPrice,
        trigger_price: openOrd.pricetype === 'SL' ? targetModPrice : 0,
      })
      say('Modify sent', voiceEnabled)
      setStatusMsg(`Modified ${openOrd.orderid} -> ${targetModPrice}`)
      refreshBooks()
    } catch (e) {
      say('Modify failed', voiceEnabled)
      setStatusMsg((e as Error).message)
    }
  }

  const openQuickTrade = () => {
    setQtForm({
      action: 'BUY',
      pricetype: 'LIMIT',
      product: prd,
      quantity: orderQty,
      price: roundToStep(ltp, step),
      trigger_price: 0,
    })
    setQtOpen(true)
  }

  const submitQuickTrade = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!terminalRef.current || !symbol) return
    try {
      await terminalRef.current.placeTicket({ symbol, exchange, ...qtForm })
      say('Order Sent', voiceEnabled)
      setStatusMsg(`QT ${qtForm.action} ${qtForm.quantity} @ ${qtForm.price}`)
      setQtOpen(false)
      refreshBooks()
    } catch (err) {
      say('Order failed', voiceEnabled)
      setStatusMsg((err as Error).message)
    }
  }

  if (!sym || sym.quoteOnly || sym.synthetic) return null

  const longBtnLabel = direction === 'LONG' ? (hasLines ? 'CLR' : 'Armed') : 'LONG'
  const shortBtnLabel = direction === 'SHORT' ? (hasLines ? 'CLR' : 'Armed') : 'SHORT'
  const isLive = wsState === 'connected' || wsState === 'live'

  return (
    <div className="flex flex-col gap-1 border-b border-border bg-background/95 px-2 py-1 text-[11px] font-mono select-none">
      {/* ROW 1: Display Fields (POS, PND, AVG, M2M, STS, MSG) + Lots, MIS, Tgt, SL, Buf, Step */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-white">
          POS:{' '}
          <strong className={netPos > 0 ? 'text-emerald-400' : netPos < 0 ? 'text-rose-400' : ''}>
            {netPos}
          </strong>
        </span>
        <span className="rounded bg-amber-300 px-1.5 py-0.5 text-black">
          PND: <strong className="text-red-700">{pendingQty}</strong>
        </span>
        <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-white">
          AVG: <strong>{avgPrice.toFixed(2)}</strong>
        </span>
        <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-white">
          M2M:{' '}
          <strong className={m2m > 0 ? 'text-emerald-400' : m2m < 0 ? 'text-rose-400' : ''}>
            {m2m.toFixed(0)}
          </strong>
        </span>
        <span className="rounded bg-muted px-1.5 py-0.5">
          STS: <strong>{latestStatus}</strong>
        </span>
        <span className="min-w-[110px] max-w-[240px] truncate rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-200">
          MSG: {statusMsg}
        </span>

        <span
          className={`rounded px-1.5 py-0.5 font-bold text-white ${
            isLive ? 'bg-emerald-800' : 'bg-red-900'
          }`}
        >
          {isLive ? 'OA: LIVE' : 'OA: OFF'}
        </span>

        <select
          value={lots}
          onChange={(e) => setLotsBySymbol((prev) => ({ ...prev, [symbol]: Number(e.target.value) }))}
          className="rounded border border-border bg-blue-950 px-1.5 py-0.5 font-bold text-white"
          title={`Base lot size: ${baseLotSize}`}
        >
          {Array.from({ length: 20 }, (_, i) => i + 1).map((n) => (
            <option key={n} value={n}>
              {n * baseLotSize} ({n}L)
            </option>
          ))}
        </select>

        <select
          value={prd}
          onChange={(e) => setPrd(e.target.value as ProductCode)}
          className="rounded border border-border bg-background px-1 py-0.5"
        >
          <option value="MIS">MIS</option>
          <option value="NRML">NRML</option>
          <option value="CNC">CNC</option>
        </select>

        <label className="flex items-center gap-0.5">
          <span>Tgt:</span>
          <input
            type="number"
            value={tgtPoints}
            onChange={(e) => setTgtPoints(Number(e.target.value))}
            className="w-12 rounded border border-border bg-background px-1 py-0.5"
          />
        </label>

        <label className="flex items-center gap-0.5">
          <span>SL:</span>
          <input
            type="number"
            value={slPoints}
            onChange={(e) => setSlPoints(Number(e.target.value))}
            className="w-12 rounded border border-border bg-background px-1 py-0.5"
          />
        </label>

        <label className="flex items-center gap-0.5">
          <span>Buf:</span>
          <input
            type="number"
            step="0.25"
            value={buffer}
            onChange={(e) => setBuffer(Number(e.target.value))}
            className="w-12 rounded border border-border bg-background px-1 py-0.5"
          />
        </label>

        <label className="flex items-center gap-0.5">
          <span>Step:</span>
          <input
            type="number"
            step="0.05"
            value={step}
            onChange={(e) => setStep(Number(e.target.value))}
            className="w-12 rounded border border-border bg-background px-1 py-0.5"
          />
        </label>

        <button
          type="button"
          onClick={() => setVoiceEnabled((v) => !v)}
          className={`rounded px-1.5 py-0.5 font-bold ${
            voiceEnabled ? 'bg-sky-700 text-white' : 'bg-muted text-muted-foreground'
          }`}
        >
          {voiceEnabled ? 'TTS: ON' : 'TTS: OFF'}
        </button>
      </div>

      {/* ROW 2: Trading Buttons Only (Click on-canvas EN / TG / SL badges directly to arm) */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={handleBuy}
          className="rounded bg-emerald-700 px-2.5 py-0.5 font-bold text-white hover:bg-emerald-600"
        >
          BUY
        </button>
        <button
          type="button"
          onClick={handleSell}
          className="rounded bg-rose-800 px-2.5 py-0.5 font-bold text-white hover:bg-rose-700"
        >
          SELL
        </button>
        <button
          type="button"
          onClick={handleLongBtn}
          className={`rounded px-2.5 py-0.5 font-bold text-white ${
            direction === 'LONG'
              ? 'bg-emerald-600 ring-2 ring-emerald-300'
              : 'bg-emerald-950 hover:bg-emerald-900'
          }`}
        >
          {longBtnLabel}
        </button>
        <button
          type="button"
          onClick={handleShortBtn}
          className={`rounded px-2.5 py-0.5 font-bold text-white ${
            direction === 'SHORT'
              ? 'bg-red-600 ring-2 ring-red-300'
              : 'bg-rose-950 hover:bg-rose-900'
          }`}
        >
          {shortBtnLabel}
        </button>
        <button
          type="button"
          onClick={handleSquareOff}
          className="rounded bg-yellow-700 px-2.5 py-0.5 font-bold text-white hover:bg-yellow-600"
        >
          SQ
        </button>
        <button
          type="button"
          onClick={handleCancelAll}
          className="rounded bg-zinc-600 px-2.5 py-0.5 font-bold text-white hover:bg-zinc-500"
        >
          CXL
        </button>
        <button
          type="button"
          onClick={handleModify}
          className="rounded bg-zinc-700 px-2.5 py-0.5 font-bold text-white hover:bg-zinc-600"
        >
          Mod
        </button>
        <button
          type="button"
          onClick={openQuickTrade}
          className="rounded bg-rose-500 px-2.5 py-0.5 font-bold text-white hover:bg-rose-400"
        >
          QT
        </button>
      </div>

      {/* Quick Trade (QT) Modal */}
      {qtOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
          <form
            onSubmit={submitQuickTrade}
            className="w-72 space-y-2 rounded-lg border border-border bg-popover p-4 text-xs shadow-xl"
          >
            <div className="text-sm font-bold">Quick Trade: {symbol}</div>
            <div className="grid grid-cols-2 items-center gap-2">
              <span>Action</span>
              <select
                value={qtForm.action}
                onChange={(e) => setQtForm({ ...qtForm, action: e.target.value as OrderSide })}
                className="rounded border border-border bg-background p-1"
              >
                <option value="BUY">BUY</option>
                <option value="SELL">SELL</option>
              </select>

              <span>Type</span>
              <select
                value={qtForm.pricetype}
                onChange={(e) => setQtForm({ ...qtForm, pricetype: e.target.value as PriceType })}
                className="rounded border border-border bg-background p-1"
              >
                <option value="LIMIT">LIMIT</option>
                <option value="SL">SL</option>
                <option value="SL-M">SL-M</option>
                <option value="MARKET">MARKET</option>
              </select>

              <span>Product</span>
              <select
                value={qtForm.product}
                onChange={(e) => setQtForm({ ...qtForm, product: e.target.value as ProductCode })}
                className="rounded border border-border bg-background p-1"
              >
                <option value="MIS">MIS</option>
                <option value="NRML">NRML</option>
                <option value="CNC">CNC</option>
              </select>

              <span>Quantity</span>
              <input
                type="number"
                value={qtForm.quantity}
                onChange={(e) => setQtForm({ ...qtForm, quantity: Number(e.target.value) })}
                className="rounded border border-border bg-background p-1"
              />

              <span>Limit Price</span>
              <input
                type="number"
                step="0.05"
                value={qtForm.price}
                onChange={(e) => setQtForm({ ...qtForm, price: Number(e.target.value) })}
                className="rounded border border-border bg-background p-1"
              />

              <span>Trigger Price</span>
              <input
                type="number"
                step="0.05"
                value={qtForm.trigger_price}
                onChange={(e) => setQtForm({ ...qtForm, trigger_price: Number(e.target.value) })}
                className="rounded border border-border bg-background p-1"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setQtOpen(false)}
                className="rounded border border-border px-2.5 py-1"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded bg-primary px-2.5 py-1 font-semibold text-primary-foreground"
              >
                Place Order
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}

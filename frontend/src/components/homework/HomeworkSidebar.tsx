import { useEffect, useMemo, useRef, useState } from 'react'
import { fmtCompactMoney, fmtMoney } from '@/lib/homework/parser'
import type {
  MappedPsyNote,
  NoteTone,
  OrderFilterType,
  PanelScope,
  ParsedOrder,
  PnlBucket,
  PsychologyNoteInput,
  RoundTrip,
  SidebarTab,
  TimelineData,
} from '@/lib/homework/types'

interface HomeworkSidebarProps {
  open: boolean
  width: number
  isMobile: boolean
  scope: PanelScope
  onScopeChange: (s: PanelScope) => void
  activeTab: SidebarTab
  onTabChange: (t: SidebarTab) => void
  timeline: TimelineData
  scopedOrders: ParsedOrder[]
  scopedRts: RoundTrip[]
  scopedPsy: MappedPsyNote[]
  activeDateISO: string
  selectedOrderUid: number | null
  selectedRTId: number | null
  selectedPsyUid: string | null
  onFocusOrder: (uid: number, panToBar: boolean) => void
  onFocusRoundTrip: (rtId: number, scrollRow?: boolean) => void
  onFocusPsyNote: (note: MappedPsyNote) => void
  onAddPsyNote: (dateISO: string, note: PsychologyNoteInput) => Promise<void>
  onDeletePsyNote: (sessionId: string, rawId: string) => Promise<void>
  chargesPerOrder: number
  onChargesChange: (val: number) => void
  replayPlaying: boolean
  replayIdx: number
  replaySpeed: 1 | 2
  onReplayPrev: () => void
  onReplayNext: () => void
  onReplayToggle: () => void
  onReplaySpeedToggle: () => void
}

function calcBucketStats(rts: RoundTrip[], chargesPerOrd: number) {
  const n = rts.length
  if (!n) return { n: 0, wins: 0, losses: 0, wr: 0, gross: 0, net: 0, avg: 0 }
  let wins = 0
  let gross = 0
  let net = 0
  rts.forEach((r) => {
    const np = r.pnl - r.legs * chargesPerOrd
    if (np > 0) wins++
    gross += r.pnl
    net += np
  })
  return { n, wins, losses: n - wins, wr: (wins / n) * 100, gross, net, avg: net / n }
}

const ORDER_TYPE_STYLES: Record<string, string> = {
  LE: 'bg-[#00e676]/12 text-emerald-400 border-[#00e676]/35',
  LX: 'bg-[#f472b6]/12 text-pink-400 border-[#f472b6]/35',
  SE: 'bg-[#ff5252]/12 text-red-400 border-[#ff5252]/35',
  SX: 'bg-[#38bdf8]/12 text-sky-400 border-[#38bdf8]/35',
  CANC: 'bg-neutral-500/15 text-neutral-400 border-neutral-400/40 border-dashed',
}

export function HomeworkSidebar(props: HomeworkSidebarProps) {
  const {
    open,
    width,
    isMobile,
    scope,
    onScopeChange,
    activeTab,
    onTabChange,
    timeline,
    scopedOrders,
    scopedRts,
    scopedPsy,
    activeDateISO,
    selectedOrderUid,
    selectedRTId,
    selectedPsyUid,
    onFocusOrder,
    onFocusRoundTrip,
    onFocusPsyNote,
    onAddPsyNote,
    onDeletePsyNote,
    chargesPerOrder,
    onChargesChange,
    replayPlaying,
    replayIdx,
    replaySpeed,
    onReplayPrev,
    onReplayNext,
    onReplayToggle,
    onReplaySpeedToggle,
  } = props

  const [orderSearch, setOrderSearch] = useState('')
  const [orderFilterType, setOrderFilterType] = useState<OrderFilterType>('ALL')
  const [activeBucketKey, setActiveBucketKey] = useState<string | null>(null)

  // Psychology note composer state
  const [showNoteForm, setShowNoteForm] = useState(false)
  const [noteTag, setNoteTag] = useState('A-GAME SETUP')
  const [noteTone, setNoteTone] = useState<NoteTone>('sky')
  const [noteStart, setNoteStart] = useState('09:15')
  const [noteEnd, setNoteEnd] = useState('09:45')
  const [noteTitle, setNoteTitle] = useState('')
  const [noteBody, setNoteBody] = useState('')
  const [savingNote, setSavingNote] = useState(false)

  const sparklineRef = useRef<HTMLCanvasElement | null>(null)
  const pnlEqCanvasRef = useRef<HTMLCanvasElement | null>(null)

  const multiDay = scope !== 'day'

  // Filtered Orders
  const filteredOrders = useMemo(() => {
    const q = orderSearch.trim().toLowerCase()
    return scopedOrders.filter((o) => {
      if (orderFilterType === 'CANCELLED') {
        if (!o.cancelled) return false
      } else if (orderFilterType !== 'ALL') {
        if (o.tradeType !== orderFilterType || o.cancelled) return false
      }
      if (!q) return true
      return (
        o.time24.includes(q) ||
        o.time12.toLowerCase().includes(q) ||
        o.shortDate.toLowerCase().includes(q) ||
        o.contract.toLowerCase().includes(q) ||
        o.orderType.toLowerCase().includes(q) ||
        o.tradeType.toLowerCase().includes(q) ||
        o.status.toLowerCase().includes(q) ||
        String(o.price).includes(q)
      )
    })
  }, [scopedOrders, orderFilterType, orderSearch])

  // Round-trip stats
  const rtSummary = useMemo(() => {
    const wins = scopedRts.filter((r) => r.pnl > 0).length
    const losses = scopedRts.filter((r) => r.pnl <= 0).length
    const wr = scopedRts.length ? ((wins / scopedRts.length) * 100).toFixed(1) : '0.0'
    const tot = scopedRts.reduce((s, r) => s + r.pnl, 0)
    return { wins, losses, wr, tot }
  }, [scopedRts])

  // Equity Sparkline for RT tab
  useEffect(() => {
    if (activeTab !== 'roundtrips' || !open) return
    const sc = sparklineRef.current
    if (!sc) return
    const timer = window.setTimeout(() => {
      const rect = sc.getBoundingClientRect()
      if (rect.width < 10) return
      const sdpr = window.devicePixelRatio || 1
      sc.width = Math.floor(rect.width * sdpr)
      sc.height = Math.floor(rect.height * sdpr)
      const sctx = sc.getContext('2d')
      if (!sctx) return
      sctx.setTransform(sdpr, 0, 0, sdpr, 0, 0)
      const w = rect.width
      const h = rect.height
      sctx.clearRect(0, 0, w, h)

      let cum = 0
      const pts = [0]
      scopedRts.forEach((r) => {
        cum += r.pnl
        pts.push(cum)
      })
      const minV = Math.min(...pts, 0)
      const maxV = Math.max(...pts, 0)
      const range = Math.max(100, maxV - minV)
      const padX = 6
      const padY = 5
      const mapX = (i: number) =>
        padX + (pts.length > 1 ? i / (pts.length - 1) : 0) * (w - padX * 2)
      const mapY = (v: number) => padY + (1 - (v - minV) / range) * (h - padY * 2)

      const y0 = mapY(0)
      sctx.strokeStyle = '#262626'
      sctx.lineWidth = 1
      sctx.setLineDash([3, 3])
      sctx.beginPath()
      sctx.moveTo(padX, y0)
      sctx.lineTo(w - padX, y0)
      sctx.stroke()
      sctx.setLineDash([])

      sctx.strokeStyle = cum >= 0 ? '#4ade80' : '#f87171'
      sctx.lineWidth = 1.6
      sctx.beginPath()
      pts.forEach((v, i) => {
        const x = mapX(i)
        const y = mapY(v)
        if (i === 0) sctx.moveTo(x, y)
        else sctx.lineTo(x, y)
      })
      sctx.stroke()

      const selIdx = scopedRts.findIndex((r) => r.id === selectedRTId)
      if (selIdx >= 0) {
        sctx.fillStyle = '#ffffff'
        sctx.beginPath()
        sctx.arc(mapX(selIdx + 1), mapY(pts[selIdx + 1]), 3.2, 0, Math.PI * 2)
        sctx.fill()
      }
    }, 20)
    return () => window.clearTimeout(timer)
  }, [activeTab, open, width, scopedRts, selectedRTId])

  // P&L Analytics computation
  const pnlModel = useMemo(() => {
    const rts = scopedRts
    const ords = scopedOrders
    const notes = scopedPsy
    const chg = Number(chargesPerOrder) || 0
    if (!rts.length) return null

    const netPnlOf = (r: RoundTrip) => +(r.pnl - r.legs * chg).toFixed(2)
    const netList = rts.map((r) => ({ rt: r, net: netPnlOf(r) }))
    const winsArr = netList.filter((x) => x.net > 0)
    const lossArr = netList.filter((x) => x.net <= 0)
    const grossTotal = rts.reduce((s, r) => s + r.pnl, 0)
    const totalCharges = rts.reduce((s, r) => s + r.legs * chg, 0)
    const netTotal = grossTotal - totalCharges
    const totalLots = rts.reduce((s, r) => s + r.totalLots, 0)
    const winRate = (winsArr.length / rts.length) * 100

    const grossWins = winsArr.reduce((s, x) => s + x.net, 0)
    const grossLosses = Math.abs(lossArr.reduce((s, x) => s + x.net, 0))
    const avgWin = winsArr.length ? grossWins / winsArr.length : 0
    const avgLoss = lossArr.length ? grossLosses / lossArr.length : 0
    const profitFactor =
      grossLosses > 0 ? grossWins / grossLosses : grossWins > 0 ? Infinity : 0
    const payoffRatio = avgLoss > 0 ? avgWin / avgLoss : avgWin > 0 ? Infinity : 0
    const breakevenWR =
      Number.isFinite(payoffRatio) && payoffRatio > 0 ? 100 / (1 + payoffRatio) : 0
    const expectancyTrade = netTotal / rts.length
    const expectancyLot = totalLots > 0 ? netTotal / totalLots : 0

    let outlierNet = netTotal
    if (netList.length >= 3) {
      const sorted = netList.map((x) => x.net).sort((a, b) => a - b)
      outlierNet = sorted.slice(1, -1).reduce((s, v) => s + v, 0)
    }

    let cum = 0
    let peak = 0
    let maxDD = 0
    const eqPts = [0]
    const ddPts = [0]
    let curWinS = 0
    let maxWinS = 0
    let curLossS = 0
    let maxLossS = 0
    netList.forEach((x) => {
      cum += x.net
      if (cum > peak) peak = cum
      const dd = cum - peak
      if (dd < maxDD) maxDD = dd
      eqPts.push(cum)
      ddPts.push(dd)
      if (x.net > 0) {
        curWinS++
        curLossS = 0
        if (curWinS > maxWinS) maxWinS = curWinS
      } else {
        curLossS++
        curWinS = 0
        if (curLossS > maxLossS) maxLossS = curLossS
      }
    })

    const giveback = Math.max(0, peak - cum)
    const recoveryFactor =
      Math.abs(maxDD) > 0 ? netTotal / Math.abs(maxDD) : netTotal > 0 ? Infinity : 0

    const revRts = rts.filter((r) => r.isRevenge)
    const revStats = calcBucketStats(revRts, chg)

    const cancOrds = ords.filter((o) => o.cancelled)
    const cancRate = ords.length ? ((cancOrds.length / ords.length) * 100).toFixed(1) : '0.0'

    const avgHoldWin = winsArr.length
      ? winsArr.reduce((s, x) => s + x.rt.duration, 0) / winsArr.length
      : 0
    const avgHoldLoss = lossArr.length
      ? lossArr.reduce((s, x) => s + x.rt.duration, 0) / lossArr.length
      : 0
    const dispRatio = avgHoldWin > 0 ? avgHoldLoss / avgHoldWin : 0

    const bucketMap = new Map<string, PnlBucket>()
    const reg = (key: string, label: string, subset: RoundTrip[]) => {
      bucketMap.set(key, { key, label, rts: subset })
      return { key, label, subset, stats: calcBucketStats(subset, chg) }
    }

    reg('rev_2m', 'Revenge Entries (≤2m after loss)', revRts)

    const dirRows = [
      reg('dir_L', 'LONG (CE)', rts.filter((r) => r.direction === 'LONG')),
      reg('dir_S', 'SHORT (PE)', rts.filter((r) => r.direction === 'SHORT')),
    ]

    const ordTypeRows = ['Market', 'Limit', 'SL']
      .map((ot) =>
        reg(
          `ot_${ot}`,
          `${ot} Entry`,
          rts.filter((r) => r.entryOrderType.toLowerCase().includes(ot.toLowerCase()))
        )
      )
      .filter((x) => x.stats.n > 0)

    const sizingRows = [
      { key: 'sz_const', label: 'Single-Entry (Constant)', subset: rts.filter((r) => !r.scaledIn) },
      { key: 'sz_avgd', label: 'Averaged Down', subset: rts.filter((r) => r.averagedDown) },
      {
        key: 'sz_scale',
        label: 'Scaled-In (Non-Avg)',
        subset: rts.filter((r) => r.scaledIn && !r.averagedDown),
      },
    ]
      .filter((x) => x.subset.length > 0)
      .map((x) => reg(x.key, x.label, x.subset))

    const lotRows = [
      { key: 'lot_12', label: '1 – 2 Lots Peak', subset: rts.filter((r) => r.peakLots <= 2) },
      {
        key: 'lot_35',
        label: '3 – 5 Lots Peak',
        subset: rts.filter((r) => r.peakLots > 2 && r.peakLots <= 5),
      },
      { key: 'lot_6p', label: '6+ Lots Peak', subset: rts.filter((r) => r.peakLots > 5) },
    ]
      .filter((x) => x.subset.length > 0)
      .map((x) => reg(x.key, x.label, x.subset))

    const holdRows = [
      { key: 'h_lt2', label: '< 2 min', subset: rts.filter((r) => r.duration < 2) },
      {
        key: 'h_2_5',
        label: '2 – 5 min',
        subset: rts.filter((r) => r.duration >= 2 && r.duration < 5),
      },
      {
        key: 'h_5_15',
        label: '5 – 15 min',
        subset: rts.filter((r) => r.duration >= 5 && r.duration < 15),
      },
      { key: 'h_15p', label: '15+ min', subset: rts.filter((r) => r.duration >= 15) },
    ]
      .filter((x) => x.subset.length > 0)
      .map((x) => reg(x.key, x.label, x.subset))

    const winWindows = [
      { key: 'tw_1', label: '09:15 – 09:45', a: 555, b: 585 },
      { key: 'tw_2', label: '09:45 – 11:00', a: 585, b: 660 },
      { key: 'tw_3', label: '11:00 – 13:30', a: 660, b: 810 },
      { key: 'tw_4', label: '13:30 – 14:30', a: 810, b: 870 },
      { key: 'tw_5', label: '14:30 – 15:30', a: 870, b: 960 },
    ]
      .map((w) =>
        reg(
          w.key,
          w.label,
          rts.filter((r) => r.startMins >= w.a && r.startMins < w.b)
        )
      )
      .filter((x) => x.stats.n > 0)

    const weekdayRows = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri']
      .map((wd) =>
        reg(
          `wd_${wd}`,
          wd,
          rts.filter((r) => r.weekday === wd)
        )
      )
      .filter((x) => x.stats.n > 0)

    const emaRows = [
      { key: 'ema_with', label: 'With EMA 21', subset: rts.filter((r) => r.withEma) },
      { key: 'ema_ctr', label: 'Counter EMA 21', subset: rts.filter((r) => !r.withEma) },
    ]
      .filter((x) => x.subset.length > 0)
      .map((x) => reg(x.key, x.label, x.subset))

    const stochRows = [
      {
        key: 'st_os',
        label: 'Stoch < 20 (Oversold)',
        subset: rts.filter((r) => r.stochZone === 'OS'),
      },
      {
        key: 'st_mid',
        label: 'Stoch 20–80 (Mid)',
        subset: rts.filter((r) => r.stochZone === 'MID'),
      },
      {
        key: 'st_ob',
        label: 'Stoch > 80 (Overbought)',
        subset: rts.filter((r) => r.stochZone === 'OB'),
      },
    ]
      .filter((x) => x.subset.length > 0)
      .map((x) => reg(x.key, x.label, x.subset))

    const avgWinMfe = winsArr.length
      ? winsArr.reduce((s, x) => s + x.rt.mfe, 0) / winsArr.length
      : 0
    const avgWinMae = winsArr.length
      ? winsArr.reduce((s, x) => s + x.rt.mae, 0) / winsArr.length
      : 0
    const avgLossMfe = lossArr.length
      ? lossArr.reduce((s, x) => s + x.rt.mfe, 0) / lossArr.length
      : 0
    const avgLossMae = lossArr.length
      ? lossArr.reduce((s, x) => s + x.rt.mae, 0) / lossArr.length
      : 0

    const psyTagMap = new Map<string, { tag: string; count: number; rtSet: Set<RoundTrip> }>()
    notes.forEach((n) => {
      if (!psyTagMap.has(n.tag)) psyTagMap.set(n.tag, { tag: n.tag, count: 0, rtSet: new Set() })
      const entry = psyTagMap.get(n.tag)!
      entry.count++
      rts.forEach((r) => {
        if (r.dateISO === n.dateISO && r.endIdx >= n.startIdx && r.startIdx <= n.endIdx) {
          entry.rtSet.add(r)
        }
      })
    })
    const psyTagRows = Array.from(psyTagMap.values())
      .map((e, i) => reg(`psytag_${i}`, `${e.tag} (${e.count}x)`, Array.from(e.rtSet)))
      .sort((a, b) => a.stats.net - b.stats.net)

    return {
      chg,
      rts,
      ords,
      grossTotal,
      totalCharges,
      netTotal,
      totalLots,
      winsArr,
      lossArr,
      winRate,
      breakevenWR,
      expectancyTrade,
      expectancyLot,
      profitFactor,
      payoffRatio,
      avgWin,
      avgLoss,
      outlierNet,
      peak,
      maxDD,
      giveback,
      recoveryFactor,
      maxWinS,
      maxLossS,
      cancRate,
      cancOrds,
      revStats,
      avgHoldWin,
      avgHoldLoss,
      dispRatio,
      avgWinMfe,
      avgWinMae,
      avgLossMfe,
      avgLossMae,
      eqPts,
      ddPts,
      dirRows,
      ordTypeRows,
      sizingRows,
      lotRows,
      holdRows,
      winWindows,
      weekdayRows,
      emaRows,
      stochRows,
      psyTagRows,
      bucketMap,
    }
  }, [scopedRts, scopedOrders, scopedPsy, chargesPerOrder])

  // Draw P&L Equity & Underwater Drawdown canvas
  useEffect(() => {
    if (activeTab !== 'pnl' || !open || !pnlModel) return
    const c = pnlEqCanvasRef.current
    if (!c) return
    const rect = c.getBoundingClientRect()
    if (rect.width < 20) return
    const sdpr = window.devicePixelRatio || 1
    c.width = Math.floor(rect.width * sdpr)
    c.height = Math.floor(rect.height * sdpr)
    const g = c.getContext('2d')
    if (!g) return
    g.setTransform(sdpr, 0, 0, sdpr, 0, 0)
    const w = rect.width
    const h = rect.height
    g.clearRect(0, 0, w, h)

    const { eqPts, ddPts } = pnlModel
    const eqH = Math.floor(h * 0.65)
    const ddTop = eqH + 4
    const ddH = h - ddTop - 4
    const padX = 6
    const mapX = (i: number) =>
      padX + (eqPts.length > 1 ? i / (eqPts.length - 1) : 0) * (w - padX * 2)

    const minE = Math.min(...eqPts, 0)
    const maxE = Math.max(...eqPts, 0)
    const rE = Math.max(100, maxE - minE)
    const mapEY = (v: number) => 6 + (1 - (v - minE) / rE) * (eqH - 10)

    const y0 = mapEY(0)
    g.strokeStyle = '#262626'
    g.lineWidth = 1
    g.setLineDash([3, 3])
    g.beginPath()
    g.moveTo(padX, y0)
    g.lineTo(w - padX, y0)
    g.stroke()
    g.setLineDash([])

    const lastEq = eqPts[eqPts.length - 1] || 0
    g.strokeStyle = lastEq >= 0 ? '#4ade80' : '#f87171'
    g.lineWidth = 1.6
    g.beginPath()
    eqPts.forEach((v, i) => {
      const x = mapX(i)
      const y = mapEY(v)
      if (i === 0) g.moveTo(x, y)
      else g.lineTo(x, y)
    })
    g.stroke()

    g.strokeStyle = '#1c1c1c'
    g.beginPath()
    g.moveTo(0, eqH + 2)
    g.lineTo(w, eqH + 2)
    g.stroke()

    const minD = Math.min(...ddPts, -100)
    const mapDY = (v: number) => ddTop + (Math.abs(v) / Math.abs(minD)) * ddH
    g.fillStyle = 'rgba(255, 82, 82, 0.25)'
    g.strokeStyle = '#f87171'
    g.lineWidth = 1.1
    g.beginPath()
    g.moveTo(mapX(0), ddTop)
    ddPts.forEach((v, i) => g.lineTo(mapX(i), mapDY(v)))
    g.lineTo(mapX(ddPts.length - 1), ddTop)
    g.closePath()
    g.fill()
    g.beginPath()
    ddPts.forEach((v, i) => {
      const x = mapX(i)
      const y = mapDY(v)
      if (i === 0) g.moveTo(x, y)
      else g.lineTo(x, y)
    })
    g.stroke()
  }, [activeTab, open, width, pnlModel])

  const activeBucket =
    activeBucketKey && pnlModel ? pnlModel.bucketMap.get(activeBucketKey) ?? null : null

  const renderBarGroup = (
    items: Array<{
      key: string
      label: string
      subset: RoundTrip[]
      stats: ReturnType<typeof calcBucketStats>
    }>
  ) => {
    const maxAbs = Math.max(100, ...items.map((it) => Math.abs(it.stats.net)))
    return items.map((it) => {
      const st = it.stats
      const pctW = Math.min(100, (Math.abs(st.net) / maxAbs) * 100)
      const isPos = st.net >= 0
      const active = activeBucketKey === it.key
      return (
        <button
          key={it.key}
          type="button"
          onClick={() => {
            if (!st.n) return
            setActiveBucketKey(active ? null : it.key)
          }}
          className={`w-full rounded-md px-2 py-1.5 text-left border transition-colors cursor-pointer ${
            active
              ? 'bg-[#191919] border-white'
              : 'bg-[#0a0a0a] border-[#1c1c1c] hover:bg-[#191919] hover:border-[#3a3a3a]'
          }`}
        >
          <div className="flex items-center justify-between gap-1.5 font-mono text-[11px]">
            <span className="text-white font-medium">
              {it.label}{' '}
              <span className="text-neutral-500 font-normal">
                ({st.n} • {st.wr.toFixed(0)}%W)
              </span>
            </span>
            <span className={`font-semibold ${isPos ? 'text-emerald-400' : 'text-red-400'}`}>
              {fmtMoney(st.net, timeline.curr)}
            </span>
          </div>
          <div className="h-1 bg-[#1c1c1c] rounded-full overflow-hidden mt-1.5">
            <div
              className="h-full rounded-full"
              style={{ width: `${pctW}%`, background: isPos ? '#4ade80' : '#f87171' }}
            />
          </div>
        </button>
      )
    })
  }

  const handleSavePsyNote = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!noteTitle.trim() || !activeDateISO) return
    setSavingNote(true)
    try {
      await onAddPsyNote(activeDateISO, {
        id: `note_${Date.now()}`,
        tag: noteTag.trim().toUpperCase() || 'NOTE',
        tone: noteTone,
        title: noteTitle.trim(),
        window: `${noteStart} - ${noteEnd}`,
        startTime: noteStart,
        endTime: noteEnd,
        body: noteBody.trim(),
      })
      setNoteTitle('')
      setNoteBody('')
      setShowNoteForm(false)
    } finally {
      setSavingNote(false)
    }
  }

  if (!open) return null

  return (
    <aside
      style={
        isMobile
          ? undefined
          : { width: `${Math.max(270, Math.min(Math.round(window.innerWidth * 0.72), width))}px` }
      }
      className={
        isMobile
          ? 'absolute right-0 top-0 bottom-0 w-[92vw] max-w-[400px] h-full bg-[#0a0a0a] flex flex-col min-h-0 z-25 shadow-2xl border-l border-[#262626]'
          : 'min-w-[270px] max-w-[72vw] h-full bg-[#0a0a0a] flex flex-col min-h-0 shrink-0 z-25'
      }
    >
      {/* Panel Scope Bar */}
      <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 bg-black border-b border-[#1c1c1c] shrink-0">
        <span className="text-[10px] uppercase tracking-wider text-neutral-500 font-semibold">
          Panel Scope
        </span>
        <div className="inline-flex items-center bg-black border border-[#262626] rounded-md p-0.5 gap-0.5">
          {(['day', 'visible', 'all'] as PanelScope[]).map((sc) => (
            <button
              key={sc}
              type="button"
              onClick={() => {
                setActiveBucketKey(null)
                onScopeChange(sc)
              }}
              className={`px-2 py-0.5 rounded text-[11px] font-mono cursor-pointer transition-colors ${
                scope === sc
                  ? 'bg-[#262626] text-white font-semibold'
                  : 'text-neutral-500 hover:text-white hover:bg-[#191919]'
              }`}
            >
              {sc === 'day' ? 'Day' : sc === 'visible' ? 'Visible' : 'All'}
            </button>
          ))}
        </div>
      </div>

      {/* 4-Tab Bar */}
      <div className="grid grid-cols-4 bg-[#0a0a0a] border-b border-[#262626] shrink-0">
        {(
          [
            { id: 'orders', label: 'Orders', count: scopedOrders.length },
            { id: 'roundtrips', label: 'RT', count: scopedRts.length },
            { id: 'pnl', label: 'P&L', count: null },
            { id: 'psychology', label: 'Psychology', count: scopedPsy.length },
          ] as Array<{ id: SidebarTab; label: string; count: number | null }>
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => onTabChange(tab.id)}
            className={`py-2 px-1 text-[11.5px] border-b-2 transition-colors truncate cursor-pointer ${
              activeTab === tab.id
                ? 'text-white border-white font-semibold'
                : 'text-neutral-500 border-transparent font-medium hover:text-neutral-300'
            }`}
          >
            {tab.label}{' '}
            {tab.count !== null && (
              <span className="font-mono text-[10px] opacity-75">({tab.count})</span>
            )}
          </button>
        ))}
      </div>

      {/* TAB 1: ORDERS */}
      {activeTab === 'orders' && (
        <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
          <div className="p-2.5 border-b border-[#1c1c1c] bg-[#0a0a0a] shrink-0">
            <input
              type="text"
              value={orderSearch}
              onChange={(e) => setOrderSearch(e.target.value)}
              placeholder="Search time, contract, price, status..."
              className="w-full bg-black border border-[#262626] rounded-md px-2.5 py-1.5 text-white text-[11.5px] outline-none focus:border-[#3a3a3a] placeholder:text-neutral-600"
            />
            <div className="flex gap-1 mt-2">
              {(
                [
                  { id: 'ALL', label: 'All', cls: '' },
                  { id: 'LE', label: 'LE', cls: 'text-emerald-400' },
                  { id: 'LX', label: 'LX', cls: 'text-pink-400' },
                  { id: 'SE', label: 'SE', cls: 'text-red-400' },
                  { id: 'SX', label: 'SX', cls: 'text-sky-400' },
                  { id: 'CANCELLED', label: 'Canc', cls: 'text-neutral-400' },
                ] as Array<{ id: OrderFilterType; label: string; cls: string }>
              ).map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setOrderFilterType(f.id)}
                  className={`flex-1 py-1 px-0.5 rounded text-[10.5px] font-semibold font-mono border cursor-pointer ${f.cls} ${
                    orderFilterType === f.id
                      ? 'bg-[#262626] border-[#525252] text-white'
                      : 'bg-[#121212] border-[#1c1c1c] hover:bg-[#191919]'
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto min-h-0">
            {!filteredOrders.length ? (
              <div className="p-6 text-center text-neutral-500 text-xs">
                No matching orders in this scope.
              </div>
            ) : (
              filteredOrders.map((o) => {
                const icon = o.tradeType === 'LE' || o.tradeType === 'SX' ? '▲' : '▼'
                const badgeCls = o.cancelled
                  ? ORDER_TYPE_STYLES.CANC
                  : ORDER_TYPE_STYLES[o.tradeType]
                const active = selectedOrderUid === o.uid
                return (
                  <button
                    key={o.uid}
                    type="button"
                    onClick={() => onFocusOrder(o.uid, true)}
                    className={`w-full text-left border-b border-[#1c1c1c] py-2 px-2.5 block cursor-pointer transition-colors ${
                      o.cancelled ? 'opacity-65' : ''
                    } ${
                      active
                        ? 'bg-[#191919] border-l-2 border-l-white pl-2'
                        : 'bg-transparent hover:bg-[#121212]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold border ${badgeCls}`}
                        >
                          {icon} {o.tradeType}
                          {o.cancelled ? ' CANC' : ''}
                        </span>
                        <span
                          className={`font-semibold text-xs truncate ${
                            o.cancelled ? 'text-neutral-400' : 'text-white'
                          }`}
                        >
                          {o.contract}
                        </span>
                      </div>
                      <span
                        className={`font-mono font-semibold text-xs ${
                          o.cancelled ? 'text-neutral-400' : 'text-white'
                        }`}
                      >
                        {timeline.curr}
                        {o.price.toFixed(2)}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-1.5 mt-1 text-[10.5px] font-mono text-neutral-500">
                      <span>
                        {multiDay ? `${o.shortDate} ` : ''}
                        {o.time12} • {o.orderType} • {o.lots}L ({o.qty})
                      </span>
                      <span
                        className={
                          o.cancelled
                            ? 'text-neutral-500'
                            : o.action === 'BUY'
                              ? 'text-emerald-400'
                              : 'text-red-400'
                        }
                      >
                        {o.cancelled ? o.status : o.action}
                      </span>
                    </div>
                  </button>
                )
              })
            )}
          </div>
        </div>
      )}

      {/* TAB 2: ROUND-TRIPS + REPLAY */}
      {activeTab === 'roundtrips' && (
        <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
          <div className="p-2.5 border-b border-[#1c1c1c] bg-black shrink-0">
            <div className="flex justify-between font-mono text-[11px] mb-1.5">
              <span className="text-neutral-500">
                {rtSummary.wins}W / {rtSummary.losses}L{' '}
                <span className="text-sky-400">({rtSummary.wr}%)</span>
              </span>
              <span
                className={`font-semibold ${
                  rtSummary.tot >= 0 ? 'text-emerald-400' : 'text-red-400'
                }`}
              >
                Sum: {fmtMoney(rtSummary.tot, timeline.curr)}
              </span>
            </div>
            <canvas
              ref={sparklineRef}
              className="w-full h-[46px] block rounded-md bg-[#0a0a0a] border border-[#1c1c1c]"
            />
          </div>

          <div className="flex-1 overflow-y-auto min-h-0">
            {!scopedRts.length ? (
              <div className="p-6 text-center text-neutral-500 text-xs">
                No completed round-trips in this scope.
              </div>
            ) : (
              (() => {
                let runCum = 0
                return scopedRts.map((rt) => {
                  runCum = +(runCum + rt.pnl).toFixed(2)
                  const isWin = rt.pnl > 0
                  const active = selectedRTId === rt.id
                  return (
                    <button
                      key={rt.id}
                      type="button"
                      onClick={() => onFocusRoundTrip(rt.id, false)}
                      className={`w-full text-left border-b border-[#1c1c1c] py-2 px-2.5 block cursor-pointer transition-colors ${
                        active
                          ? 'bg-[#191919] border-l-2 border-l-white pl-2'
                          : 'bg-transparent hover:bg-[#121212]'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className={`inline-flex items-center px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold border ${
                              rt.direction === 'LONG'
                                ? ORDER_TYPE_STYLES.LE
                                : ORDER_TYPE_STYLES.SE
                            }`}
                          >
                            {rt.direction}
                          </span>
                          <span className="font-semibold text-xs text-white truncate">
                            {rt.contract}
                          </span>
                          {(rt.averagedDown || rt.isRevenge) && (
                            <span className="font-mono text-[9.5px] inline-flex gap-1">
                              {rt.averagedDown && <span className="text-amber-400">AVG</span>}
                              {rt.isRevenge && <span className="text-red-400">REV</span>}
                            </span>
                          )}
                        </div>
                        <span
                          className={`font-mono font-semibold text-xs ${
                            isWin ? 'text-emerald-400' : 'text-red-400'
                          }`}
                        >
                          {fmtMoney(rt.pnl, timeline.curr)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-1.5 mt-1 text-[10.5px] font-mono text-neutral-500">
                        <span>
                          {multiDay ? `${rt.shortDate} ` : ''}
                          {rt.startTime24} → {rt.endTime24} ({rt.duration}m)
                        </span>
                        <span>
                          Peak {rt.peakLots}L • {rt.legs} legs
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-1.5 mt-0.5 text-[10.5px] font-mono text-neutral-600">
                        <span>
                          Avg {timeline.curr}
                          {rt.avgEntry.toFixed(2)} → {timeline.curr}
                          {rt.avgExit.toFixed(2)}
                        </span>
                        <span
                          className={
                            runCum >= 0 ? 'text-emerald-400/75' : 'text-red-400/75'
                          }
                        >
                          Cum {fmtMoney(runCum, timeline.curr)}
                        </span>
                      </div>
                    </button>
                  )
                })
              })()
            )}
          </div>

          {/* Replay Bar */}
          <div className="p-2.5 border-t border-[#262626] bg-black shrink-0">
            <div className="flex justify-between items-center mb-1.5">
              <span className="text-[10px] uppercase tracking-wider text-neutral-500 font-semibold">
                Trade Replay
              </span>
              <span className="font-mono text-[10.5px] text-neutral-300">
                {!scopedRts.length
                  ? 'No Trades'
                  : replayIdx >= 0 && replayIdx < scopedRts.length
                    ? `${replayIdx + 1} / ${scopedRts.length}`
                    : `Ready (${scopedRts.length} RT)`}
              </span>
            </div>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={onReplayPrev}
                className="flex-1 py-1 px-2 rounded bg-[#121212] border border-[#262626] text-neutral-300 hover:bg-[#202020] hover:text-white text-[11px] font-medium cursor-pointer"
              >
                ◀ Prev
              </button>
              <button
                type="button"
                onClick={onReplayToggle}
                className="flex-[1.25] py-1 px-2 rounded bg-white border border-white text-black font-semibold text-[11px] hover:bg-neutral-200 cursor-pointer"
              >
                {replayPlaying ? '⏸ Pause' : '▶ Play'}
              </button>
              <button
                type="button"
                onClick={onReplayNext}
                className="flex-1 py-1 px-2 rounded bg-[#121212] border border-[#262626] text-neutral-300 hover:bg-[#202020] hover:text-white text-[11px] font-medium cursor-pointer"
              >
                Next ▶
              </button>
              <button
                type="button"
                onClick={onReplaySpeedToggle}
                className="py-1 px-2 rounded bg-[#121212] border border-[#262626] text-neutral-300 hover:bg-[#202020] hover:text-white font-mono text-[11px] cursor-pointer"
              >
                {replaySpeed}x
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: P&L STATISTICAL ANALYSIS */}
      {activeTab === 'pnl' && (
        <div className="flex-1 overflow-y-auto min-h-0">
          <div className="p-2.5 flex flex-col gap-2.5">
            {!pnlModel ? (
              <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-6 text-center text-neutral-500 text-xs">
                No completed round-trips in the current scope.
                <br />
                Switch Panel Scope to <b>All</b> or import/sync a session.
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between bg-[#121212] border border-[#1c1c1c] rounded-md px-2.5 py-1.5">
                  <span className="text-[11px] text-neutral-500">
                    Brokerage &amp; Charges / Order ({timeline.curr})
                  </span>
                  <input
                    type="number"
                    min={0}
                    step={5}
                    value={chargesPerOrder}
                    onChange={(e) => onChargesChange(Math.max(0, Number(e.target.value) || 0))}
                    className="w-16 bg-black border border-[#262626] rounded px-1.5 py-0.5 text-white font-mono text-[11px] outline-none focus:border-[#3a3a3a]"
                  />
                </div>

                {/* MODULE 1: CORE EDGE SCORECARD */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    <span>Core Edge Scorecard</span>
                    <span className="font-mono text-neutral-300">
                      {pnlModel.rts.length} RTs • {pnlModel.totalLots.toFixed(0)}L
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        {pnlModel.chg > 0 ? 'Net P&L' : 'Gross P&L'}
                      </div>
                      <div
                        className={`font-mono text-[13px] font-semibold ${
                          pnlModel.netTotal >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}
                      >
                        {fmtMoney(pnlModel.netTotal, timeline.curr)}
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        {pnlModel.chg > 0
                          ? `Gross ${fmtCompactMoney(pnlModel.grossTotal, timeline.curr)} • Fee ${timeline.curr}${pnlModel.totalCharges.toFixed(0)}`
                          : `Peak ${fmtCompactMoney(pnlModel.peak, timeline.curr)}`}
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        Win Rate vs Breakeven
                      </div>
                      <div
                        className={`font-mono text-[13px] font-semibold ${
                          pnlModel.winRate >= pnlModel.breakevenWR
                            ? 'text-emerald-400'
                            : 'text-red-400'
                        }`}
                      >
                        {pnlModel.winRate.toFixed(1)}%
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        {pnlModel.winsArr.length}W / {pnlModel.lossArr.length}L • BE{' '}
                        {pnlModel.breakevenWR.toFixed(1)}%
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">Expectancy</div>
                      <div
                        className={`font-mono text-[13px] font-semibold ${
                          pnlModel.expectancyTrade >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}
                      >
                        {fmtMoney(pnlModel.expectancyTrade, timeline.curr)}
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        {fmtMoney(pnlModel.expectancyLot, timeline.curr)} / lot
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        Profit Factor / Payoff
                      </div>
                      <div className="font-mono text-[13px] font-semibold text-white">
                        {Number.isFinite(pnlModel.profitFactor)
                          ? pnlModel.profitFactor.toFixed(2)
                          : '∞'}{' '}
                        <span className="text-[10.5px] text-neutral-500">PF</span>
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        Payoff{' '}
                        {Number.isFinite(pnlModel.payoffRatio)
                          ? pnlModel.payoffRatio.toFixed(2)
                          : '∞'}
                        x ({fmtCompactMoney(pnlModel.avgWin, timeline.curr)} /{' '}
                        {fmtCompactMoney(-pnlModel.avgLoss, timeline.curr)})
                      </div>
                    </div>
                    <div className="col-span-2 bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2 flex items-center justify-between">
                      <span className="text-[10px] text-neutral-500">
                        Outlier Check (Ex-Best &amp; Ex-Worst Trade)
                      </span>
                      <span
                        className={`font-mono text-xs font-semibold ${
                          pnlModel.outlierNet >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}
                      >
                        {pnlModel.rts.length >= 3
                          ? fmtMoney(pnlModel.outlierNet, timeline.curr)
                          : 'Need 3+ RTs'}
                      </span>
                    </div>
                  </div>
                </div>

                {/* MODULE 2: EQUITY CURVE, DRAWDOWN & STREAKS */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    <span>Equity &amp; Underwater Drawdown</span>
                    <span className="font-mono text-red-400">
                      Max DD {fmtMoney(pnlModel.maxDD, timeline.curr)}
                    </span>
                  </div>
                  <canvas
                    ref={pnlEqCanvasRef}
                    className="w-full h-[110px] block rounded-md bg-[#050505] border border-[#1c1c1c] mb-2"
                  />
                  <div className="grid grid-cols-2 gap-1.5">
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        Recovery / Giveback
                      </div>
                      <div className="font-mono text-[13px] font-semibold text-white">
                        {Number.isFinite(pnlModel.recoveryFactor)
                          ? pnlModel.recoveryFactor.toFixed(2)
                          : '∞'}
                        x
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        Giveback {timeline.curr}
                        {pnlModel.giveback.toLocaleString('en-IN', {
                          maximumFractionDigits: 0,
                        })}
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">Max Streaks</div>
                      <div className="font-mono text-[13px] font-semibold">
                        <span className="text-emerald-400">{pnlModel.maxWinS}W</span> /{' '}
                        <span className="text-red-400">{pnlModel.maxLossS}L</span>
                      </div>
                      <div className="font-mono text-[10px] text-neutral-500 mt-0.5">
                        Cancel rate {pnlModel.cancRate}% ({pnlModel.cancOrds.length}/
                        {pnlModel.ords.length})
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        pnlModel.revStats.n > 0 &&
                        setActiveBucketKey(activeBucketKey === 'rev_2m' ? null : 'rev_2m')
                      }
                      className={`col-span-2 rounded-md p-2 text-left border cursor-pointer transition-colors ${
                        activeBucketKey === 'rev_2m'
                          ? 'bg-[#191919] border-white'
                          : 'bg-[#0a0a0a] border-[#1c1c1c] hover:bg-[#191919] hover:border-[#3a3a3a]'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] text-neutral-500">
                          Revenge Entries (≤2m after loss) ↗
                        </span>
                        <span
                          className={`font-mono text-[11px] font-semibold ${
                            pnlModel.revStats.net >= 0 ? 'text-emerald-400' : 'text-red-400'
                          }`}
                        >
                          {pnlModel.revStats.n} trades •{' '}
                          {pnlModel.revStats.n
                            ? `${pnlModel.revStats.wr.toFixed(0)}%W • ${fmtMoney(pnlModel.revStats.net, timeline.curr)}`
                            : 'Clean (0)'}
                        </span>
                      </div>
                    </button>
                  </div>
                </div>

                {/* DRILL-DOWN DRAWER */}
                {activeBucket && activeBucket.rts.length > 0 && (
                  <div className="bg-[#121212] border border-[#525252] rounded-lg p-2.5">
                    <div className="flex items-center justify-between text-[10px] uppercase tracking-wider font-semibold mb-1.5">
                      <span className="text-white">
                        Filter: {activeBucket.label} ({activeBucket.rts.length})
                      </span>
                      <button
                        type="button"
                        onClick={() => setActiveBucketKey(null)}
                        className="px-1.5 py-0.5 rounded bg-[#191919] border border-[#262626] text-[10px] text-neutral-300 hover:text-white cursor-pointer"
                      >
                        Close
                      </button>
                    </div>
                    <div className="flex flex-col gap-1 max-h-[190px] overflow-y-auto">
                      {activeBucket.rts.map((rt) => {
                        const np = rt.pnl - rt.legs * pnlModel.chg
                        return (
                          <button
                            key={rt.id}
                            type="button"
                            onClick={() => onFocusRoundTrip(rt.id, false)}
                            className="w-full bg-[#0a0a0a] border border-[#1c1c1c] hover:bg-[#191919] hover:border-[#3a3a3a] rounded px-2 py-1.5 text-left cursor-pointer"
                          >
                            <div className="flex items-center justify-between font-mono text-[11px]">
                              <span className="text-white">
                                {rt.shortDate} {rt.startTime24} • {rt.contract} ({rt.peakLots}L)
                              </span>
                              <span
                                className={`font-semibold ${
                                  np >= 0 ? 'text-emerald-400' : 'text-red-400'
                                }`}
                              >
                                {fmtMoney(np, timeline.curr)}
                              </span>
                            </div>
                            <div className="flex items-center justify-between font-mono text-[10px] text-neutral-500 mt-0.5">
                              <span>
                                {rt.direction} • {rt.duration}m • {rt.entryOrderType}
                              </span>
                              <span>Jump to chart ↗</span>
                            </div>
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )}

                {/* MODULE 3: SIZING & EXECUTION EDGE */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    <span>Sizing &amp; Execution Edge</span>
                    <span className="font-normal normal-case">Click row to inspect</span>
                  </div>
                  <div className="flex flex-col gap-1.5">
                    {renderBarGroup(pnlModel.dirRows)}
                    {pnlModel.ordTypeRows.length > 0 && (
                      <>
                        <div className="h-1" />
                        {renderBarGroup(pnlModel.ordTypeRows)}
                      </>
                    )}
                    {pnlModel.sizingRows.length > 0 && (
                      <>
                        <div className="h-1" />
                        {renderBarGroup(pnlModel.sizingRows)}
                      </>
                    )}
                    {pnlModel.lotRows.length > 0 && (
                      <>
                        <div className="h-1" />
                        {renderBarGroup(pnlModel.lotRows)}
                      </>
                    )}
                  </div>
                </div>

                {/* MODULE 4: HOLD-TIME SYMMETRY */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    <span>Hold-Time Symmetry</span>
                    <span
                      className={`font-mono ${
                        pnlModel.dispRatio > 1.5 ? 'text-red-400' : 'text-emerald-400'
                      }`}
                    >
                      {pnlModel.dispRatio > 0 ? `${pnlModel.dispRatio.toFixed(2)}x L/W` : '--'}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 mb-2">
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">Avg Winner Hold</div>
                      <div className="font-mono text-[13px] font-semibold text-emerald-400">
                        {pnlModel.avgHoldWin.toFixed(1)}m
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">Avg Loser Hold</div>
                      <div
                        className={`font-mono text-[13px] font-semibold ${
                          pnlModel.avgHoldLoss > pnlModel.avgHoldWin * 1.4
                            ? 'text-red-400'
                            : 'text-white'
                        }`}
                      >
                        {pnlModel.avgHoldLoss.toFixed(1)}m
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-col gap-1.5">{renderBarGroup(pnlModel.holdRows)}</div>
                </div>

                {/* MODULE 5: TIME-OF-DAY & WEEKDAY */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    Time-of-Day &amp; Weekday Edge
                  </div>
                  <div className="flex flex-col gap-1.5">
                    {renderBarGroup(pnlModel.winWindows)}
                    {pnlModel.weekdayRows.length > 1 && (
                      <>
                        <div className="h-1" />
                        {renderBarGroup(pnlModel.weekdayRows)}
                      </>
                    )}
                  </div>
                </div>

                {/* MODULE 6: CHART-CONTEXT ALIGNMENT */}
                <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                  <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                    Chart Context &amp; Underlying MFE/MAE
                  </div>
                  <div className="flex flex-col gap-1.5 mb-2">
                    {renderBarGroup(pnlModel.emaRows)}
                    <div className="h-1" />
                    {renderBarGroup(pnlModel.stochRows)}
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        Winners Index MFE / MAE
                      </div>
                      <div className="font-mono text-[11.5px] font-semibold">
                        <span className="text-emerald-400">+{pnlModel.avgWinMfe.toFixed(1)}</span>{' '}
                        /{' '}
                        <span className="text-red-400">-{pnlModel.avgWinMae.toFixed(1)} pts</span>
                      </div>
                    </div>
                    <div className="bg-[#0a0a0a] border border-[#1c1c1c] rounded-md p-2">
                      <div className="text-[10px] text-neutral-500 mb-0.5">
                        Losers Index MFE / MAE
                      </div>
                      <div className="font-mono text-[11.5px] font-semibold">
                        <span className="text-emerald-400">+{pnlModel.avgLossMfe.toFixed(1)}</span>{' '}
                        /{' '}
                        <span className="text-red-400">-{pnlModel.avgLossMae.toFixed(1)} pts</span>
                      </div>
                    </div>
                  </div>
                </div>

                {/* MODULE 7: PSYCHOLOGY TAG LEDGER */}
                {pnlModel.psyTagRows.length > 0 && (
                  <div className="bg-[#121212] border border-[#1c1c1c] rounded-lg p-2.5">
                    <div className="text-[10px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
                      Psychology Tag Cost Ledger
                    </div>
                    <div className="flex flex-col gap-1.5">
                      {renderBarGroup(pnlModel.psyTagRows)}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: PSYCHOLOGY (WITH IN-APP ADD/DELETE) */}
      {activeTab === 'psychology' && (
        <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
          <div className="px-2.5 py-2 border-b border-[#1c1c1c] bg-black flex items-center justify-between gap-2 shrink-0">
            <span className="text-[10.5px] text-neutral-400 font-mono">
              {activeDateISO || 'No active day'}
            </span>
            <button
              type="button"
              disabled={!activeDateISO}
              onClick={() => setShowNoteForm((v) => !v)}
              className="px-2.5 py-1 rounded bg-white text-black font-semibold text-[11px] hover:bg-neutral-200 disabled:opacity-40 cursor-pointer"
            >
              {showNoteForm ? 'Cancel' : '+ Add Note'}
            </button>
          </div>

          {showNoteForm && (
            <form
              onSubmit={handleSavePsyNote}
              className="p-2.5 border-b border-[#262626] bg-[#121212] flex flex-col gap-2 shrink-0"
            >
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={noteTag}
                  onChange={(e) => setNoteTag(e.target.value)}
                  placeholder="Tag (e.g. FOMO, A-GAME)"
                  className="flex-1 bg-black border border-[#262626] rounded px-2 py-1 text-[11px] text-white font-mono outline-none focus:border-[#444]"
                />
                <select
                  value={noteTone}
                  onChange={(e) => setNoteTone(e.target.value as NoteTone)}
                  className="bg-black border border-[#262626] rounded px-2 py-1 text-[11px] text-white outline-none"
                >
                  <option value="green">Green (A-Game)</option>
                  <option value="red">Red (Mistake)</option>
                  <option value="amber">Amber (Warning)</option>
                  <option value="sky">Sky (Neutral)</option>
                  <option value="indigo">Indigo (Insight)</option>
                </select>
              </div>
              <div className="flex items-center gap-1.5 text-[11px] font-mono">
                <span className="text-neutral-500">Window</span>
                <input
                  type="time"
                  value={noteStart}
                  onChange={(e) => setNoteStart(e.target.value)}
                  className="bg-black border border-[#262626] rounded px-1.5 py-0.5 text-white outline-none"
                />
                <span className="text-neutral-500">to</span>
                <input
                  type="time"
                  value={noteEnd}
                  onChange={(e) => setNoteEnd(e.target.value)}
                  className="bg-black border border-[#262626] rounded px-1.5 py-0.5 text-white outline-none"
                />
              </div>
              <input
                type="text"
                required
                value={noteTitle}
                onChange={(e) => setNoteTitle(e.target.value)}
                placeholder="Headline summary of the trade window..."
                className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-[11.5px] text-white outline-none focus:border-[#444]"
              />
              <textarea
                rows={3}
                value={noteBody}
                onChange={(e) => setNoteBody(e.target.value)}
                placeholder="What happened, what emotion triggered it, and what to improve next session..."
                className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-[11px] text-neutral-200 outline-none focus:border-[#444] resize-none"
              />
              <button
                type="submit"
                disabled={savingNote || !noteTitle.trim()}
                className="w-full py-1.5 rounded bg-white text-black font-semibold text-[11.5px] hover:bg-neutral-200 disabled:opacity-50 cursor-pointer"
              >
                {savingNote ? 'Saving...' : 'Save Psychology Note'}
              </button>
            </form>
          )}

          <div className="flex-1 overflow-y-auto min-h-0 p-2.5 flex flex-col gap-2">
            {!scopedPsy.length ? (
              <div className="p-6 text-center text-neutral-500 text-xs">
                No psychology notes in this scope.
              </div>
            ) : (
              scopedPsy.map((n) => {
                const active = selectedPsyUid === n.uid
                return (
                  <div
                    key={n.uid}
                    onClick={() => onFocusPsyNote(n)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') onFocusPsyNote(n)
                    }}
                    className={`w-full text-left rounded-lg p-2.5 border transition-colors cursor-pointer ${
                      active
                        ? 'bg-[#191919] border-white'
                        : 'bg-[#121212] border-[#1c1c1c] hover:bg-[#191919] hover:border-[#3a3a3a]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 mb-1.5">
                      <span
                        style={n.badgeStyle}
                        className="inline-flex items-center px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold border"
                      >
                        {n.tag}
                      </span>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[10.5px] text-sky-400">
                          {multiDay ? `${n.shortDate} ` : ''}
                          {n.window} ↗
                        </span>
                        <button
                          type="button"
                          title="Delete note"
                          onClick={(e) => {
                            e.stopPropagation()
                            void onDeletePsyNote(n.sessionId, n.rawId)
                          }}
                          className="text-neutral-500 hover:text-red-400 text-[11px] px-1 cursor-pointer"
                        >
                          ✕
                        </button>
                      </div>
                    </div>
                    <div className="text-xs font-semibold text-white mb-1">{n.title}</div>
                    <div className="text-[11.5px] text-neutral-400 leading-relaxed">{n.body}</div>
                  </div>
                )
              })
            )}
          </div>
        </div>
      )}
    </aside>
  )
}

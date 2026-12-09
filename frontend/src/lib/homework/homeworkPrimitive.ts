import type {
  Bar,
  IPrimitive,
  PrimitiveHit,
  PrimitiveHost,
  PrimitiveRenderContext,
  ZOrder,
} from 'openalgo-charts'
import { istDateTimeToEpochSec } from './homeworkFeed'
import { CANCELLED_COLORS, MARKER_COLORS, fmtMoney } from './parser'
import type {
  HomeworkPrefs,
  MappedPsyNote,
  ParsedOrder,
  RoundTrip,
  TradeType,
} from './types'

export interface HomeworkOverlayState {
  curr: string
  orders: ParsedOrder[]
  roundTrips: RoundTrip[]
  psyNotes: MappedPsyNote[]
  selectedOrderUid: number | null
  selectedRTId: number | null
  selectedPsyUid: string | null
  markers: Record<TradeType, boolean>
  showCancelled: boolean
  markerScale: number
  showZones: boolean
  intervalSec: number
  isReplayActive: boolean
}

interface HitMarkerBox {
  cx: number
  minY: number
  maxY: number
  halfW: number
  order: ParsedOrder
  barIdx: number
}

function resolveEpochBarIndex(
  bars: readonly Bar[],
  targetEpochSec: number,
  maxTailSec: number
): number {
  if (!bars.length) return -1
  if (targetEpochSec < bars[0].time) return -1
  const lastTime = bars[bars.length - 1].time
  if (targetEpochSec >= lastTime + maxTailSec) return -1
  let lo = 0
  let hi = bars.length - 1
  let best = 0
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (bars[mid].time <= targetEpochSec) {
      best = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return best
}

function roundRectPath(
  c: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  c.beginPath()
  c.moveTo(x + r, y)
  c.lineTo(x + w - r, y)
  c.quadraticCurveTo(x + w, y, x + w, y + r)
  c.lineTo(x + w, y + h - r)
  c.quadraticCurveTo(x + w, y + h, x + w - r, y + h)
  c.lineTo(x + r, y + h)
  c.quadraticCurveTo(x, y + h, x, y + h - r)
  c.lineTo(x, y + r)
  c.quadraticCurveTo(x, y, x + r, y)
  c.closePath()
}

/**
 * OpenAlgoChart IPrimitive overlay for Trading Homework.
 *
 * Paints onto the primary price pane of OpenAlgoChart:
 * - 4-color stacked lot triangles (LE, LX, SE, SX) + dashed ghost cancelled orders
 * - Active Round-Trip or Psychology time-window highlight zones + P&L pill
 * - Subtle bottom bars indicating every completed round-trip
 * - Direct pointer hit-testing for hover tooltips & click-to-focus
 */
export class HomeworkOverlayPrimitive implements IPrimitive {
  private _host: PrimitiveHost | null = null
  private _state: HomeworkOverlayState
  private _renderedMarkers: HitMarkerBox[] = []
  private _lastBars: readonly Bar[] = []

  constructor(initial: HomeworkOverlayState) {
    this._state = initial
  }

  attached(host: PrimitiveHost): void {
    this._host = host
  }

  detached(): void {
    this._host = null
    this._renderedMarkers = []
  }

  zOrder(): ZOrder {
    return 'top'
  }

  update(next: HomeworkOverlayState): void {
    this._state = next
    this._host?.requestUpdate()
  }

  private maxClampSec(): number {
    const step = Math.max(60, this._state.intervalSec || 60)
    // In Bar Replay, hide everything strictly beyond the current revealed bar's bucket.
    // Outside replay, allow a small 30m closing grace (e.g. 15:30 auction order on 15:29 bar)
    // without letting missing future days stack onto yesterday's final bar.
    return this._state.isReplayActive ? step : Math.max(1800, step)
  }

  /** Helper to resolve a dateISO + HH:MM onto the chart's current bars. */
  resolveTimeToBarIndex(dateISO: string, time24: string): number {
    if (!this._lastBars.length) return -1
    const target = istDateTimeToEpochSec(dateISO, time24)
    return resolveEpochBarIndex(this._lastBars, target, this.maxClampSec())
  }

  /** Find orders mapped to a given bar index (for bar-hover tooltip fallback). */
  ordersAtBarIndex(barIdx: number): ParsedOrder[] {
    if (barIdx < 0 || barIdx >= this._lastBars.length) return []
    const st = this._state
    const tailSec = this.maxClampSec()
    const out: ParsedOrder[] = []
    for (const o of st.orders) {
      if (!st.markers[o.tradeType]) continue
      if (o.cancelled && !st.showCancelled) continue
      const idx = resolveEpochBarIndex(
        this._lastBars,
        istDateTimeToEpochSec(o.dateISO, o.time24),
        tailSec
      )
      if (idx === barIdx) out.push(o)
    }
    return out
  }

  draw(ctx: CanvasRenderingContext2D, rc: PrimitiveRenderContext): void {
    const bars = rc.bars?.() ?? []
    this._lastBars = bars
    this._renderedMarkers = []
    if (!bars.length) return

    const st = this._state
    const { timeScale, priceScale, plotWidth, plotHeight, dpr } = rc
    const vis = timeScale.visibleRange()
    const visStart = Math.max(0, Math.floor(vis.from) - 1)
    const visEnd = Math.min(bars.length - 1, Math.ceil(vis.to) + 1)
    const barStep = Math.max(2, timeScale.barSpacing)

    ctx.save()
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.beginPath()
    ctx.rect(0, 0, plotWidth, plotHeight)
    ctx.clip()

    const tailSec = this.maxClampSec()

    // 1. Highlight Zones (Psychology Note > Selected Round-Trip > Bottom RT strips)
    if (st.showZones) {
      const selPsy = st.selectedPsyUid
        ? st.psyNotes.find((n) => n.uid === st.selectedPsyUid)
        : undefined
      const selRt =
        !selPsy && st.selectedRTId !== null
          ? st.roundTrips.find((r) => r.id === st.selectedRTId)
          : undefined

      if (selPsy) {
        const sIdx = resolveEpochBarIndex(
          bars,
          istDateTimeToEpochSec(selPsy.dateISO, selPsy.startTime),
          tailSec
        )
        const rawEnd = resolveEpochBarIndex(
          bars,
          istDateTimeToEpochSec(selPsy.dateISO, selPsy.endTime),
          tailSec
        )
        const eIdx = rawEnd >= 0 ? rawEnd : bars.length - 1
        if (sIdx >= 0 && eIdx >= 0) {
          const x1 = timeScale.indexToX(Math.min(sIdx, eIdx)) - barStep * 0.5
          const x2 = timeScale.indexToX(Math.max(sIdx, eIdx)) + barStep * 0.5
          ctx.fillStyle = selPsy.zoneColor
          ctx.fillRect(x1, 0, Math.max(4, x2 - x1), plotHeight)
          ctx.strokeStyle = selPsy.borderColor
          ctx.lineWidth = 1.2
          ctx.setLineDash([4, 3])
          ctx.beginPath()
          ctx.moveTo(x1, 0)
          ctx.lineTo(x1, plotHeight)
          ctx.moveTo(x2, 0)
          ctx.lineTo(x2, plotHeight)
          ctx.stroke()
          ctx.setLineDash([])
        }
      } else if (selRt) {
        const sIdx = resolveEpochBarIndex(
          bars,
          istDateTimeToEpochSec(selRt.dateISO, selRt.startTime24),
          tailSec
        )
        const rawEnd = resolveEpochBarIndex(
          bars,
          istDateTimeToEpochSec(selRt.dateISO, selRt.endTime24),
          tailSec
        )
        const eIdx = rawEnd >= 0 ? rawEnd : bars.length - 1
        if (sIdx >= 0 && eIdx >= 0) {
          const x1 = timeScale.indexToX(Math.min(sIdx, eIdx)) - barStep * 0.5
          const x2 = timeScale.indexToX(Math.max(sIdx, eIdx)) + barStep * 0.5
          const isWin = selRt.pnl > 0
          ctx.fillStyle = isWin ? 'rgba(0, 230, 118, 0.13)' : 'rgba(255, 82, 82, 0.15)'
          ctx.fillRect(x1, 0, Math.max(6, x2 - x1), plotHeight)
          ctx.strokeStyle = isWin ? 'rgba(0, 230, 118, 0.65)' : 'rgba(255, 82, 82, 0.65)'
          ctx.lineWidth = 1.2
          ctx.setLineDash([4, 3])
          ctx.beginPath()
          ctx.moveTo(x1, 0)
          ctx.lineTo(x1, plotHeight)
          ctx.moveTo(x2, 0)
          ctx.lineTo(x2, plotHeight)
          ctx.stroke()
          ctx.setLineDash([])

          const midX = Math.max(95, Math.min(plotWidth - 95, (x1 + x2) / 2))
          const label = `${selRt.shortDate} ${selRt.startTime24}-${selRt.endTime24} • ${selRt.contract} • ${fmtMoney(selRt.pnl, st.curr)}`
          ctx.font = '600 10.5px ui-monospace, SFMono-Regular, Consolas, monospace'
          const tw = ctx.measureText(label).width + 16
          ctx.fillStyle = isWin ? 'rgba(8, 36, 22, 0.94)' : 'rgba(42, 12, 14, 0.94)'
          ctx.strokeStyle = isWin ? '#00e676' : '#ff5252'
          ctx.lineWidth = 1
          roundRectPath(ctx, midX - tw / 2, 12, tw, 22, 6)
          ctx.fill()
          ctx.stroke()
          ctx.fillStyle = isWin ? '#6ee7b7' : '#fca5a5'
          ctx.textAlign = 'center'
          ctx.textBaseline = 'middle'
          ctx.fillText(label, midX, 23)
        }
      } else {
        for (const rt of st.roundTrips) {
          const sIdx = resolveEpochBarIndex(
            bars,
            istDateTimeToEpochSec(rt.dateISO, rt.startTime24),
            tailSec
          )
          if (sIdx < 0) continue
          const rawEnd = resolveEpochBarIndex(
            bars,
            istDateTimeToEpochSec(rt.dateISO, rt.endTime24),
            tailSec
          )
          const eIdx = rawEnd >= 0 ? rawEnd : bars.length - 1
          if (eIdx < visStart || sIdx > visEnd) continue
          const x1 = timeScale.indexToX(sIdx) - barStep * 0.4
          const x2 = timeScale.indexToX(eIdx) + barStep * 0.4
          ctx.fillStyle =
            rt.pnl > 0 ? 'rgba(0, 230, 118, 0.38)' : 'rgba(255, 82, 82, 0.42)'
          ctx.fillRect(x1, plotHeight - 3.5, Math.max(2, x2 - x1), 3.5)
        }
      }
    }

    // 2. Group visible orders by resolved bar index
    const byBar = new Map<number, ParsedOrder[]>()
    for (const o of st.orders) {
      if (!st.markers[o.tradeType]) continue
      if (o.cancelled && !st.showCancelled) continue
      const idx = resolveEpochBarIndex(bars, istDateTimeToEpochSec(o.dateISO, o.time24), tailSec)
      if (idx < 0 || idx < visStart || idx > visEnd) continue
      let arr = byBar.get(idx)
      if (!arr) {
        arr = []
        byBar.set(idx, arr)
      }
      arr.push(o)
    }

    const mScale = Number(st.markerScale) || 1.0
    const triHalfW = Math.max(4.4, Math.min(11.5, barStep * 0.65)) * mScale
    const triH = triHalfW * 1.32
    const triGap = Math.max(2, triH * 0.22)
    const wickOffset = Math.max(5, triH * 0.45)

    let hoverOrderUid: number | null = null
    if (rc.hoverId && rc.hoverId.startsWith('hw_order:')) {
      const parsed = Number(rc.hoverId.slice('hw_order:'.length))
      if (Number.isFinite(parsed)) hoverOrderUid = parsed
    }
    const spotUid = hoverOrderUid ?? st.selectedOrderUid

    const drawTriangle = (
      cx: number,
      tipY: number,
      baseY: number,
      ord: ParsedOrder,
      isSpotlit: boolean
    ) => {
      ctx.save()
      ctx.beginPath()
      ctx.moveTo(cx, tipY)
      ctx.lineTo(cx - triHalfW, baseY)
      ctx.lineTo(cx + triHalfW, baseY)
      ctx.closePath()

      if (ord.cancelled) {
        ctx.globalAlpha = isSpotlit ? 0.92 : 0.44
        ctx.fillStyle = CANCELLED_COLORS[ord.tradeType] || '#8a8a8a'
        ctx.fill()
        ctx.globalAlpha = isSpotlit ? 1.0 : 0.65
        ctx.lineWidth = isSpotlit ? 1.9 : 1.05
        ctx.strokeStyle = isSpotlit ? '#ffffff' : '#a3a3a3'
        ctx.setLineDash(isSpotlit ? [] : [2.2, 1.4])
        ctx.stroke()
      } else {
        ctx.fillStyle = MARKER_COLORS[ord.tradeType]
        ctx.fill()
        ctx.lineWidth = isSpotlit ? 2.2 : 1.15
        ctx.strokeStyle = isSpotlit ? '#ffffff' : '#000000'
        ctx.stroke()
      }
      ctx.restore()
    }

    ctx.lineJoin = 'round'
    for (const [barIdx, list] of byBar.entries()) {
      const bar = bars[barIdx]
      if (!bar) continue
      const cx = timeScale.indexToX(barIdx)
      const yHigh = priceScale.priceToY(bar.high)
      const yLow = priceScale.priceToY(bar.low)
      if (!Number.isFinite(yHigh) || !Number.isFinite(yLow)) continue

      const aboveExec: ParsedOrder[] = []
      const aboveCanc: ParsedOrder[] = []
      const belowExec: ParsedOrder[] = []
      const belowCanc: ParsedOrder[] = []

      for (const ord of list) {
        const isAbove = ord.tradeType === 'LX' || ord.tradeType === 'SE'
        const target = isAbove
          ? ord.cancelled
            ? aboveCanc
            : aboveExec
          : ord.cancelled
            ? belowCanc
            : belowExec
        const count = Math.max(1, Math.min(12, Math.round(ord.lots || 1)))
        for (let l = 0; l < count; l++) {
          target.push(ord)
        }
      }

      const above = aboveExec.concat(aboveCanc)
      const below = belowExec.concat(belowCanc)

      for (let k = 0; k < above.length; k++) {
        const ord = above[k]
        const tipY = yHigh - wickOffset - k * (triH + triGap)
        const baseY = tipY - triH
        drawTriangle(cx, tipY, baseY, ord, spotUid === ord.uid)
        this._renderedMarkers.push({
          cx,
          minY: baseY,
          maxY: tipY,
          halfW: triHalfW,
          order: ord,
          barIdx,
        })
      }

      for (let k = 0; k < below.length; k++) {
        const ord = below[k]
        const tipY = yLow + wickOffset + k * (triH + triGap)
        const baseY = tipY + triH
        drawTriangle(cx, tipY, baseY, ord, spotUid === ord.uid)
        this._renderedMarkers.push({
          cx,
          minY: tipY,
          maxY: baseY,
          halfW: triHalfW,
          order: ord,
          barIdx,
        })
      }
    }

    ctx.restore()
  }

  hitTest(x: number, y: number, _rc: PrimitiveRenderContext): PrimitiveHit | null {
    let best: HitMarkerBox | null = null
    let bestDist = Infinity
    const pad = 6
    for (let i = this._renderedMarkers.length - 1; i >= 0; i--) {
      const m = this._renderedMarkers[i]
      if (
        x >= m.cx - m.halfW - pad &&
        x <= m.cx + m.halfW + pad &&
        y >= m.minY - pad &&
        y <= m.maxY + pad
      ) {
        const cy = (m.minY + m.maxY) * 0.5
        const d = Math.hypot(x - m.cx, y - cy)
        if (d < bestDist) {
          bestDist = d
          best = m
        }
      }
    }
    if (!best) return null
    return {
      externalId: `hw_order:${best.order.uid}`,
      zOrder: 'top',
      distance: bestDist,
      cursor: 'pointer',
    }
  }

  getOrderByUid(uid: number): ParsedOrder | null {
    return this._state.orders.find((o) => o.uid === uid) ?? null
  }
}

export function buildOverlayState(params: {
  curr: string
  orders: ParsedOrder[]
  roundTrips: RoundTrip[]
  psyNotes: MappedPsyNote[]
  selectedOrderUid: number | null
  selectedRTId: number | null
  selectedPsyUid: string | null
  prefs: HomeworkPrefs
  intervalSec: number
  isReplayActive: boolean
}): HomeworkOverlayState {
  return {
    curr: params.curr,
    orders: params.orders,
    roundTrips: params.roundTrips,
    psyNotes: params.psyNotes,
    selectedOrderUid: params.selectedOrderUid,
    selectedRTId: params.selectedRTId,
    selectedPsyUid: params.selectedPsyUid,
    markers: params.prefs.markers,
    showCancelled: params.prefs.showCancelled,
    markerScale: params.prefs.markerScale,
    showZones: params.prefs.showZones,
    intervalSec: params.intervalSec,
    isReplayActive: params.isReplayActive,
  }
}

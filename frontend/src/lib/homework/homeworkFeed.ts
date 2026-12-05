import type { Bar, BarsRequest, DataFeed } from 'openalgo-charts'
import { homeworkApi } from '@/api/homework'
import { minsToTime24, normalizeTime24, toMins } from './parser'
import type { HomeworkSessionRecord } from './types'

const IST_OFFSET_SEC = 5 * 3600 + 30 * 60

/**
 * Convert ("YYYY-MM-DD", "HH:MM" or "HH:MM:SS") in IST (UTC+05:30) to UTC epoch seconds.
 * Matches how Historify & OpenAlgoChart represent Indian market timestamps.
 */
export function istDateTimeToEpochSec(dateISO: string, time24: string): number {
  const [y, m, d] = dateISO.split('-').map(Number)
  const norm = normalizeTime24(time24)
  const [hh, mm, ss] = norm.split(':').map(Number)
  if (!y || !m || !d) return Math.floor(Date.now() / 1000)
  return Math.floor(Date.UTC(y, m - 1, d, hh || 0, mm || 0, ss || 0) / 1000) - IST_OFFSET_SEC
}

/**
 * Convert an OpenAlgoChart interval token ('1s', '5s', '1m', '5m', '1h', 'D', etc.)
 * into seconds per bar.
 */
export function intervalToSeconds(interval: string): number {
  const raw = String(interval || '1m').trim()
  const upper = raw.toUpperCase()
  if (upper === 'D' || upper === '1D') return 86400
  const mSec = raw.match(/^(\d+)s$/i)
  if (mSec) return Math.max(1, Number(mSec[1]))
  const mMin = raw.match(/^(\d+)m?$/i)
  if (mMin) return Math.max(1, Number(mMin[1])) * 60
  const mHr = raw.match(/^(\d+)h$/i)
  if (mHr) return Math.max(1, Number(mHr[1])) * 3600
  return 60
}

/**
 * Convert an OpenAlgoChart interval token ('1s', '5s', '1', '1m', '5', '5m', '15', '1H', 'D', etc.)
 * into minutes per bar (or 'D' for daily).
 */
export function intervalToMinutes(interval: string): number | 'D' {
  const raw = String(interval || '1m').trim()
  const upper = raw.toUpperCase()
  if (upper === 'D' || upper === '1D') return 'D'
  const mSec = raw.match(/^(\d+)s$/i)
  if (mSec) return Math.max(1, Number(mSec[1])) / 60
  const mMin = raw.match(/^(\d+)m?$/i)
  if (mMin) return Math.max(1, Number(mMin[1]))
  const mHr = raw.match(/^(\d+)h$/i)
  if (mHr) return Math.max(1, Number(mHr[1])) * 60
  return 1
}

/**
 * Resample raw 1-minute Homework sessions for a symbol into `openalgo-charts` Bar[]
 * sorted chronologically in UTC seconds.
 */
export function sessionsToChartBars(
  sessions: HomeworkSessionRecord[],
  interval: string
): Bar[] {
  const tf = intervalToMinutes(interval)
  const sorted = sessions.slice().sort((a, b) => a.dateISO.localeCompare(b.dateISO))
  const out: Bar[] = []

  for (const sess of sorted) {
    const rawCandles = (sess.candles || [])
      .slice()
      .sort((a, b) => toMins(a[0]) - toMins(b[0]))
    if (!rawCandles.length) continue

    if (tf === 'D') {
      const o = Number(rawCandles[0][1])
      let h = -Infinity
      let l = Infinity
      let v = 0
      for (const c of rawCandles) {
        if (Number(c[2]) > h) h = Number(c[2])
        if (Number(c[3]) < l) l = Number(c[3])
        v += Number(c[5] || 0)
      }
      const cl = Number(rawCandles[rawCandles.length - 1][4])
      out.push({
        time: istDateTimeToEpochSec(sess.dateISO, '09:15'),
        open: o,
        high: h,
        low: l,
        close: cl,
        volume: Math.round(v),
      })
      continue
    }

    const firstMin = toMins(rawCandles[0][0])
    const anchorMin = firstMin >= 555 && firstMin <= 560 ? 555 : firstMin
    let curBucket: number | null = null
    let curBar: Bar | null = null

    for (const c of rawCandles) {
      const m = toMins(c[0])
      const bKey = tf === 1 ? m : Math.floor((m - anchorMin) / tf)
      if (bKey !== curBucket || !curBar) {
        const barMins = tf === 1 ? m : anchorMin + bKey * tf
        curBar = {
          time: istDateTimeToEpochSec(sess.dateISO, minsToTime24(barMins)),
          open: Number(c[1]),
          high: Number(c[2]),
          low: Number(c[3]),
          close: Number(c[4]),
          volume: Math.round(Number(c[5] || 0)),
        }
        out.push(curBar)
        curBucket = bKey
      } else {
        if (Number(c[2]) > curBar.high) curBar.high = Number(c[2])
        if (Number(c[3]) < curBar.low) curBar.low = Number(c[3])
        curBar.close = Number(c[4])
        curBar.volume = Math.round((curBar.volume ?? 0) + Number(c[5] || 0))
      }
    }
  }

  return out
}

/**
 * Create a DataFeed for OpenAlgoChart backed by the live Homework sessions ref,
 * plus on-demand Historify DuckDB fetches for seconds timeframes (`1s`, `5s`, `15s`, ...).
 */
export function createHomeworkFeed(
  getSessionsForSymbol: (symbol: string) => HomeworkSessionRecord[]
): DataFeed {
  const secondsCache = new Map<string, Promise<Bar[]>>()

  const filterWindow = (allBars: Bar[], req: BarsRequest): Bar[] => {
    const from = req.from
    const to = req.to
    if (Number.isFinite(from) && Number.isFinite(to)) {
      return allBars.filter((b) => b.time >= (from as number) && b.time <= (to as number))
    }
    if (Number.isFinite(from)) {
      return allBars.filter((b) => b.time >= (from as number))
    }
    if (Number.isFinite(to)) {
      return allBars.filter((b) => b.time <= (to as number))
    }
    return allBars
  }

  return {
    async getBars(req: BarsRequest): Promise<Bar[]> {
      if (!req.symbol) return []
      const sessions = getSessionsForSymbol(req.symbol)

      if (/^\d+s$/i.test(req.interval.trim())) {
        const sortedDates = sessions.map((s) => s.dateISO).sort()
        const toDateISO = (sec: number) =>
          new Date((sec + IST_OFFSET_SEC) * 1000).toISOString().slice(0, 10)
        const startDate =
          sortedDates[0] ||
          (Number.isFinite(req.from) ? toDateISO(req.from as number) : toDateISO(Date.now() / 1000 - 86400))
        const endDate =
          sortedDates[sortedDates.length - 1] ||
          (Number.isFinite(req.to) ? toDateISO(req.to as number) : toDateISO(Date.now() / 1000))
        const exchange = sessions.find((s) => s.exchange)?.exchange || req.exchange || ''
        const cacheKey = `${req.symbol}::${exchange}::${req.interval}::${startDate}::${endDate}`

        let pending = secondsCache.get(cacheKey)
        if (!pending) {
          pending = homeworkApi
            .getOrDownloadCandles({
              symbol: req.symbol,
              exchange,
              interval: req.interval,
              startDate,
              endDate,
              autoDownload: false,
            })
            .then((res) => {
              const days = res.days || {}
              const out: Bar[] = []
              for (const dateISO of Object.keys(days).sort()) {
                for (const c of days[dateISO] || []) {
                  out.push({
                    time: istDateTimeToEpochSec(dateISO, String(c[0])),
                    open: Number(c[1]),
                    high: Number(c[2]),
                    low: Number(c[3]),
                    close: Number(c[4]),
                    volume: Math.round(Number(c[5] || 0)),
                  })
                }
              }
              return out
            })
            .catch(() => [])
          secondsCache.set(cacheKey, pending)
        }
        const secBars = await pending
        return filterWindow(secBars, req)
      }

      if (!sessions.length) return []
      const allBars = sessionsToChartBars(sessions, req.interval)
      if (!allBars.length) return []
      return filterWindow(allBars, req)
    },
  }
}

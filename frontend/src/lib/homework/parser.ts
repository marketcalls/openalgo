import { dbGet, dbPut } from './storage'
import type {
  ChartBar,
  DayBound,
  HomeworkCandleTuple,
  HomeworkOrderTuple,
  HomeworkPrefs,
  HomeworkSessionRecord,
  MaConfig,
  MappedPsyNote,
  NoteTone,
  ParsedOrder,
  PsychologyNoteInput,
  RoundTrip,
  TimelineData,
  TradeType,
} from './types'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

export const MARKER_COLORS: Record<TradeType, string> = {
  LE: '#00e676',
  LX: '#f472b6',
  SE: '#ff5252',
  SX: '#38bdf8',
}

export const CANCELLED_COLORS: Record<TradeType, string> = {
  LE: '#6f8f80',
  LX: '#9c7c8d',
  SE: '#9c7477',
  SX: '#708a9c',
}

export const TONE_STYLES: Record<
  NoteTone,
  { badge: { background: string; color: string; borderColor: string }; zone: string; border: string }
> = {
  green: {
    badge: {
      background: 'rgba(0,230,118,0.12)',
      color: '#4ade80',
      borderColor: 'rgba(0,230,118,0.35)',
    },
    zone: 'rgba(0,230,118,0.12)',
    border: '#00e676',
  },
  red: {
    badge: {
      background: 'rgba(255,82,82,0.14)',
      color: '#f87171',
      borderColor: 'rgba(255,82,82,0.38)',
    },
    zone: 'rgba(255,82,82,0.15)',
    border: '#ff5252',
  },
  amber: {
    badge: {
      background: 'rgba(245,158,11,0.13)',
      color: '#fbbf24',
      borderColor: 'rgba(245,158,11,0.35)',
    },
    zone: 'rgba(245,158,11,0.12)',
    border: '#f59e0b',
  },
  sky: {
    badge: {
      background: 'rgba(56,189,248,0.13)',
      color: '#38bdf8',
      borderColor: 'rgba(56,189,248,0.35)',
    },
    zone: 'rgba(56,189,248,0.12)',
    border: '#38bdf8',
  },
  indigo: {
    badge: {
      background: 'rgba(129,140,248,0.14)',
      color: '#a5b4fc',
      borderColor: 'rgba(129,140,248,0.35)',
    },
    zone: 'rgba(129,140,248,0.11)',
    border: '#818cf8',
  },
}

export function pad2(n: number | string): string {
  return String(n).padStart(2, '0')
}

export function parseDateToISO(input?: string | null): string {
  if (!input) {
    const now = new Date()
    return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`
  }
  const s = String(input).trim()
  let m = s.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})/)
  if (m) return `${m[1]}-${pad2(m[2])}-${pad2(m[3])}`

  m = s.match(/^(\d{1,2})[-/](\d{1,2})[-/](\d{4})/)
  if (m) return `${m[3]}-${pad2(m[2])}-${pad2(m[1])}`

  m = s.match(/^(\d{1,2})[\s-]+([A-Za-z]{3,9})[\s,-]+(\d{4})/)
  if (m) {
    const mi = MONTHS.findIndex((x) => m![2].toLowerCase().startsWith(x.toLowerCase()))
    if (mi >= 0) return `${m[3]}-${pad2(mi + 1)}-${pad2(m[1])}`
  }

  m = s.match(/^([A-Za-z]{3,9})[\s]+(\d{1,2})[\s,]+(\d{4})/)
  if (m) {
    const mi = MONTHS.findIndex((x) => m![1].toLowerCase().startsWith(x.toLowerCase()))
    if (mi >= 0) return `${m[3]}-${pad2(mi + 1)}-${pad2(m[2])}`
  }

  const dt = new Date(s)
  if (!Number.isNaN(dt.getTime())) {
    return `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}`
  }
  const now = new Date()
  return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`
}

export function formatDateLabel(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  return `${pad2(d)} ${MONTHS[m - 1] || m} ${y}`
}

export function formatShortDate(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return iso
  return `${pad2(d)} ${MONTHS[m - 1] || m}`
}

export function getWeekdayName(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  if (!y || !m || !d) return 'Mon'
  const dt = new Date(y, m - 1, d)
  return WEEKDAYS[dt.getDay()]
}

export function toMins(t24: string): number {
  const p = String(t24 || '00:00')
    .split(':')
    .map(Number)
  return (p[0] || 0) * 60 + (p[1] || 0) + (p[2] || 0) / 60
}

export function minsToTime24(mins: number): string {
  const h = Math.floor(mins / 60) % 24
  const m = Math.floor(mins % 60)
  return `${pad2(h)}:${pad2(m)}`
}

export function minsToTime12(mins: number): string {
  let h = Math.floor(mins / 60) % 24
  const m = Math.floor(mins % 60)
  const ap = h >= 12 ? 'PM' : 'AM'
  h = h % 12
  if (h === 0) h = 12
  return `${pad2(h)}:${pad2(m)} ${ap}`
}

export function normalizeTime24(raw?: string | null): string {
  if (!raw) return '09:15'
  const s = String(raw).trim().toUpperCase()
  const m12 = s.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)$/)
  if (m12) {
    let h = Number(m12[1])
    const min = Number(m12[2])
    const sec = Number(m12[3] || 0)
    if (m12[4] === 'PM' && h < 12) h += 12
    if (m12[4] === 'AM' && h === 12) h = 0
    return sec > 0 ? `${pad2(h)}:${pad2(min)}:${pad2(sec)}` : `${pad2(h)}:${pad2(min)}`
  }
  const m24 = s.match(/(\d{1,2}):(\d{2})(?::(\d{2}))?/)
  if (m24) {
    const sec = Number(m24[3] || 0)
    return sec > 0
      ? `${pad2(Number(m24[1]))}:${pad2(Number(m24[2]))}:${pad2(sec)}`
      : `${pad2(Number(m24[1]))}:${pad2(Number(m24[2]))}`
  }
  return '09:15'
}

export function fmtMoney(val: number, curr = '₹', withSign = true): string {
  const num = Number(val) || 0
  const absStr = Math.abs(num).toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  if (!withSign) return `${curr}${absStr}`
  return `${num >= 0 ? '+' : '-'}${curr}${absStr}`
}

export function fmtCompactMoney(val: number, curr = '₹'): string {
  const num = Number(val) || 0
  const sign = num >= 0 ? '+' : '-'
  const a = Math.abs(num)
  if (a >= 100000) return `${sign}${curr}${(a / 100000).toFixed(2)}L`
  if (a >= 10000) return `${sign}${curr}${(a / 1000).toFixed(1)}k`
  return `${sign}${curr}${a.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`
}

const SYMBOL_CANONICAL_MAP: Record<string, string> = {
  NIFTY: 'NIFTY',
  'NIFTY 50': 'NIFTY',
  NIFTY50: 'NIFTY',
  'NIFTY-50': 'NIFTY',
  NIFTY_50: 'NIFTY',
  'NIFTY 50 INDEX': 'NIFTY',
  BANKNIFTY: 'BANKNIFTY',
  'NIFTY BANK': 'BANKNIFTY',
  'BANK NIFTY': 'BANKNIFTY',
  FINNIFTY: 'FINNIFTY',
  'NIFTY FIN SERVICE': 'FINNIFTY',
  MIDCPNIFTY: 'MIDCPNIFTY',
  'NIFTY MID SELECT': 'MIDCPNIFTY',
}

/** Collapse index display aliases (e.g. 'Nifty', 'NIFTY 50') to OpenAlgo's canonical symbol ('NIFTY'). */
export function canonicalHomeworkSymbol(rawSymbol?: string | null): string {
  const sym = String(rawSymbol || '').trim()
  if (!sym) return ''
  if (sym.toUpperCase().includes('(DEMO)')) return sym
  const upper = sym.toUpperCase().replace(/\s+/g, ' ')
  return SYMBOL_CANONICAL_MAP[upper] ?? sym
}

function psyNoteDedupKey(n: PsychologyNoteInput): string {
  const nid = String(n.id || '').trim()
  if (nid) return nid
  return `${n.startTime || ''}|${n.endTime || ''}|${n.title || ''}`
}

/**
 * Merge two HomeworkSessionRecord objects for the same canonical symbol & dateISO.
 * Preserves 1m candles (taking the richer set), avoids order double-counting,
 * and unions psychology notes cleanly.
 */
export function mergeHomeworkSessionRecords(
  existing: HomeworkSessionRecord | undefined,
  incoming: HomeworkSessionRecord,
  canonicalSymbol?: string
): HomeworkSessionRecord {
  const sym = canonicalSymbol || canonicalHomeworkSymbol(incoming.symbol)
  const dateISO = incoming.dateISO || existing?.dateISO || ''
  const id = `${sym}::${dateISO}`
  if (!existing) {
    return {
      ...incoming,
      id,
      symbol: sym,
      dateLabel: incoming.dateLabel || formatDateLabel(dateISO),
    }
  }

  const exCandles = existing.candles || []
  const inCandles = incoming.candles || []
  const pickIncomingCandles =
    inCandles.length > exCandles.length ||
    (inCandles.length === exCandles.length && Boolean(incoming.hasRawCandles) && !existing.hasRawCandles)
  const mergedCandles = pickIncomingCandles ? inCandles : exCandles
  const hasRawCandles = Boolean(existing.hasRawCandles || incoming.hasRawCandles)

  const exOrders = existing.orders || []
  const inOrders = incoming.orders || []
  const exUpd = existing.updatedAt || 0
  const inUpd = incoming.updatedAt || 0
  const mergedOrders =
    exOrders.length === 0
      ? inOrders
      : inOrders.length === 0
        ? exOrders
        : inUpd >= exUpd
          ? inOrders
          : exOrders

  const noteMap = new Map<string, PsychologyNoteInput>()
  for (const n of existing.psychologyNotes || []) noteMap.set(psyNoteDedupKey(n), n)
  for (const n of incoming.psychologyNotes || []) noteMap.set(psyNoteDedupKey(n), n)

  return {
    id,
    symbol: sym,
    exchange: incoming.exchange || existing.exchange || inferExchangeForSymbol(sym),
    dateISO,
    dateLabel: incoming.dateLabel || existing.dateLabel || formatDateLabel(dateISO),
    currencySymbol: incoming.currencySymbol || existing.currencySymbol || '₹',
    lotSize: incoming.lotSize || existing.lotSize || 65,
    hasRawCandles,
    candles: mergedCandles,
    orders: mergedOrders,
    psychologyNotes: Array.from(noteMap.values()),
    updatedAt: Math.max(exUpd, inUpd, Date.now()),
  }
}

/** Infer default exchange from symbol name */
export function inferExchangeForSymbol(symbol: string): string {
  const s = symbol.trim().toUpperCase()
  if (
    s === 'NIFTY' ||
    s === 'NIFTY 50' ||
    s === 'NIFTY50' ||
    s === 'BANKNIFTY' ||
    s === 'NIFTY BANK' ||
    s === 'FINNIFTY' ||
    s === 'MIDCPNIFTY' ||
    s === 'NIFTYNXT50'
  ) {
    return 'NSE_INDEX'
  }
  if (s === 'SENSEX' || s === 'BSE SENSEX' || s === 'BANKEX') {
    return 'BSE_INDEX'
  }
  return 'NSE'
}

export function extractSessionFromHtml(htmlText: string): Record<string, unknown> {
  let raw: string | null = null
  const markerRe = /\/\*__SESSION_DATA_START__\*\/([\s\S]*?)\/\*__SESSION_DATA_END__\*\//
  const m = htmlText.match(markerRe)
  if (m) {
    raw = m[1]
      .replace(/^\s*(?:const|let|var)\s+SESSION_DATA\s*=\s*/, '')
      .replace(/;\s*$/, '')
      .trim()
  } else {
    const idx = htmlText.indexOf('SESSION_DATA')
    if (idx >= 0) {
      const eq = htmlText.indexOf('=', idx)
      const start = htmlText.indexOf('{', eq)
      if (start >= 0) {
        let depth = 0
        let inStr = false
        let quote = ''
        let esc = false
        let end = -1
        for (let i = start; i < htmlText.length; i++) {
          const ch = htmlText[i]
          if (inStr) {
            if (esc) esc = false
            else if (ch === '\\') esc = true
            else if (ch === quote) inStr = false
          } else {
            if (ch === '"' || ch === "'" || ch === '`') {
              inStr = true
              quote = ch
            } else if (ch === '{') depth++
            else if (ch === '}') {
              depth--
              if (depth === 0) {
                end = i
                break
              }
            }
          }
        }
        if (end > start) raw = htmlText.slice(start, end + 1)
      }
    }
  }
  if (!raw) throw new Error('No SESSION_DATA found in HTML file')
  return JSON.parse(raw)
}

function parseTimestampToDateAndTime(
  val: unknown,
  fallbackDate?: string
): { dateISO: string; time24: string } | null {
  if (typeof val === 'number' || /^\d{10,13}$/.test(String(val).trim())) {
    let n = Number(val)
    if (n < 1e12) n *= 1000
    const dt = new Date(n)
    if (!Number.isNaN(dt.getTime())) {
      const iso = `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}`
      const t24 = `${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`
      return { dateISO: iso, time24: t24 }
    }
  }
  const s = String(val || '').trim()
  const mFull = s.match(
    /^(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})[T\s]+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)/i
  )
  if (mFull) {
    return { dateISO: parseDateToISO(mFull[1]), time24: normalizeTime24(mFull[2]) }
  }
  if (/^\d{1,2}:\d{2}/.test(s)) {
    return { dateISO: fallbackDate || parseDateToISO(), time24: normalizeTime24(s) }
  }
  const dt = new Date(s)
  if (!Number.isNaN(dt.getTime())) {
    const iso = `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}`
    const t24 = `${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`
    return { dateISO: iso, time24: t24 }
  }
  return null
}

function parseCsvLines(text: string): string[][] {
  const lines = text
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n')
    .split('\n')
    .filter((l) => l.trim().length > 0)
  return lines.map((line) => {
    const out: string[] = []
    let cur = ''
    let inQ = false
    for (let i = 0; i < line.length; i++) {
      const ch = line[i]
      if (ch === '"') {
        if (inQ && line[i + 1] === '"') {
          cur += '"'
          i++
        } else {
          inQ = !inQ
        }
      } else if (ch === ',' && !inQ) {
        out.push(cur.trim())
        cur = ''
      } else {
        cur += ch
      }
    }
    out.push(cur.trim())
    return out
  })
}

export function parseRawMinuteData(
  text: string,
  filename: string,
  preferredSymbol?: string,
  activeSymbol?: string
): { symbol: string; byDate: Map<string, Map<string, HomeworkCandleTuple>> } {
  const symbolGuess = canonicalHomeworkSymbol(
    (preferredSymbol || '').trim() ||
      activeSymbol ||
      filename
        .replace(/\.[^.]+$/, '')
        .replace(/[_-]+/g, ' ')
        .replace(/\b(1m|min|ohlc|ohlcv|data|candles)\b/gi, '')
        .trim()
        .toUpperCase() ||
      'NIFTY'
  )

  const byDate = new Map<string, Map<string, HomeworkCandleTuple>>()
  const addRow = (
    dateISO: string,
    time24: string,
    o: number,
    h: number,
    l: number,
    c: number,
    v?: number
  ) => {
    if (!Number.isFinite(o) || !Number.isFinite(h) || !Number.isFinite(l) || !Number.isFinite(c)) {
      return
    }
    if (!byDate.has(dateISO)) byDate.set(dateISO, new Map())
    byDate
      .get(dateISO)!
      .set(
        time24,
        v !== undefined && Number.isFinite(v) ? [time24, o, h, l, c, v] : [time24, o, h, l, c]
      )
  }

  const trimmed = text.trim()
  if (trimmed.startsWith('[') || trimmed.startsWith('{')) {
    const parsed = JSON.parse(trimmed)
    const arr = Array.isArray(parsed)
      ? parsed
      : parsed.candles || parsed.data || parsed.bars || []
    const sym =
      (parsed && !Array.isArray(parsed) && (parsed.symbol || parsed.meta?.symbol)) || symbolGuess
    const fallbackDate =
      parsed && !Array.isArray(parsed) && parsed.date
        ? parseDateToISO(parsed.date)
        : parseDateToISO()
    for (const row of arr) {
      if (Array.isArray(row) && row.length >= 5) {
        const dt = parseTimestampToDateAndTime(row[0], fallbackDate)
        if (dt) {
          addRow(
            dt.dateISO,
            dt.time24,
            Number(row[1]),
            Number(row[2]),
            Number(row[3]),
            Number(row[4]),
            row[5] !== undefined ? Number(row[5]) : undefined
          )
        }
      } else if (row && typeof row === 'object') {
        const kDate = row.date || row.Date || row.DATE
        const kTime =
          row.time ||
          row.Time ||
          row.TIME ||
          row.timestamp ||
          row.Timestamp ||
          row.datetime ||
          row.Datetime ||
          row.t
        let dt: { dateISO: string; time24: string } | null = null
        if (kDate && kTime && !String(kTime).includes('-') && !String(kTime).includes('/')) {
          dt = { dateISO: parseDateToISO(kDate), time24: normalizeTime24(kTime) }
        } else {
          dt = parseTimestampToDateAndTime(kTime || kDate, fallbackDate)
        }
        if (dt) {
          const v =
            row.volume !== undefined
              ? Number(row.volume)
              : row.Volume !== undefined
                ? Number(row.Volume)
                : undefined
          addRow(
            dt.dateISO,
            dt.time24,
            Number(row.open ?? row.Open ?? row.o),
            Number(row.high ?? row.High ?? row.h),
            Number(row.low ?? row.Low ?? row.l),
            Number(row.close ?? row.Close ?? row.c),
            v
          )
        }
      }
    }
    return { symbol: String(sym), byDate }
  }

  const rows = parseCsvLines(trimmed)
  if (rows.length < 2) throw new Error('CSV file has fewer than 2 rows')
  const hdr = rows[0].map((h) => h.toLowerCase().replace(/[^a-z0-9]/g, ''))
  const idxOf = (names: string[]) => hdr.findIndex((h) => names.includes(h))

  const iDt = idxOf(['datetime', 'timestamp', 'time', 'dateandtime', 'ts'])
  const iDate = idxOf(['date', 'tradingdate', 'day'])
  const iTimeOnly = idxOf(['time', 'minute', 'hhmm'])
  const iO = idxOf(['open', 'o'])
  const iH = idxOf(['high', 'h'])
  const iL = idxOf(['low', 'l'])
  const iC = idxOf(['close', 'c', 'ltp'])
  const iV = idxOf(['volume', 'vol', 'v'])

  if (iO < 0 || iH < 0 || iL < 0 || iC < 0) {
    throw new Error('Could not find Open/High/Low/Close columns in CSV')
  }

  for (let r = 1; r < rows.length; r++) {
    const cols = rows[r]
    if (cols.length < 5) continue
    let dt: { dateISO: string; time24: string } | null = null
    if (iDate >= 0 && iTimeOnly >= 0 && iDate !== iTimeOnly) {
      dt = { dateISO: parseDateToISO(cols[iDate]), time24: normalizeTime24(cols[iTimeOnly]) }
    } else {
      const rawTs = cols[iDt >= 0 ? iDt : iDate >= 0 ? iDate : 0]
      dt = parseTimestampToDateAndTime(rawTs)
    }
    if (!dt) continue
    addRow(
      dt.dateISO,
      dt.time24,
      Number(cols[iO]),
      Number(cols[iH]),
      Number(cols[iL]),
      Number(cols[iC]),
      iV >= 0 ? Number(cols[iV]) : undefined
    )
  }
  return { symbol: symbolGuess, byDate }
}

export interface NormalizedTradesSession {
  symbol: string
  exchange: string
  dateISO: string
  lotSize: number
  currencySymbol: string
  orders: HomeworkOrderTuple[]
  psychologyNotes: PsychologyNoteInput[]
}

function isSessionEnvelopeItem(v: unknown): v is Record<string, unknown> {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false
  const rec = v as Record<string, unknown>
  return Array.isArray(rec.orders) || Array.isArray(rec.trades) || Array.isArray(rec.data)
}

/**
 * Normalize a single or multi-day Trades-Only JSON payload (e.g. screenshot-extracted orders).
 *
 * Accepts:
 * 1) Array of day objects: [{ symbol, exchange?, date, lotSize?, orders, psychologyNotes? }, ...]
 * 2) Single day object: { date, symbol, exchange?, lotSize?, orders: [...], psychologyNotes?: [...] }
 * 3) Meta wrapper: { meta: { symbol, date, lotSize }, orders: [...], psychologyNotes?: [...] }
 * 4) Raw array of order tuples or order objects [...]
 */
export function normalizeTradesOnlyBatch(
  rawJson: unknown,
  fallbacks?: {
    symbol?: string
    exchange?: string
    dateISO?: string
    lotSize?: number
  }
): NormalizedTradesSession[] {
  if (Array.isArray(rawJson)) {
    if (!rawJson.length) {
      throw new Error('Trades JSON array is empty')
    }
    if (rawJson.every(isSessionEnvelopeItem)) {
      return rawJson.map((item) => normalizeTradesOnlyPayload(item, fallbacks))
    }
  }
  return [normalizeTradesOnlyPayload(rawJson, fallbacks)]
}

/**
 * Normalize Trades-Only JSON (e.g. screenshot-extracted orders) into
 * standard HomeworkOrderTuple[] and optional session metadata.
 */
export function normalizeTradesOnlyPayload(
  rawJson: unknown,
  fallbacks?: {
    symbol?: string
    exchange?: string
    dateISO?: string
    lotSize?: number
  }
): NormalizedTradesSession {
  let obj: Record<string, unknown> = {}
  let rawOrders: unknown[] = []

  if (Array.isArray(rawJson)) {
    if (rawJson.length > 0 && rawJson.every(isSessionEnvelopeItem)) {
      return normalizeTradesOnlyPayload(rawJson[0], fallbacks)
    }
    rawOrders = rawJson
  } else if (rawJson && typeof rawJson === 'object') {
    obj = rawJson as Record<string, unknown>
    const arr = obj.orders ?? obj.trades ?? obj.data
    if (!Array.isArray(arr)) {
      throw new Error('Trades JSON must contain an "orders" (or "trades") array')
    }
    rawOrders = arr
  } else {
    throw new Error('Invalid JSON structure')
  }

  const meta = (obj.meta && typeof obj.meta === 'object' ? obj.meta : {}) as Record<string, unknown>
  const symbol = canonicalHomeworkSymbol(
    String(meta.symbol || obj.symbol || fallbacks?.symbol?.trim() || 'NIFTY')
  )
  const exchange = String(
    meta.exchange ||
      obj.exchange ||
      fallbacks?.exchange?.trim() ||
      inferExchangeForSymbol(symbol)
  )
    .trim()
    .toUpperCase()
  const dateISO = parseDateToISO(
    String(meta.date || obj.date || obj.dateISO || fallbacks?.dateISO?.trim() || '')
  )
  const lotSize =
    Math.max(
      1,
      Number(meta.lotSize || obj.lotSize || fallbacks?.lotSize || 65) || 65
    )
  const currencySymbol = String(meta.currencySymbol || obj.currencySymbol || '₹')

  const openNetByContract = new Map<string, number>()
  const orders: HomeworkOrderTuple[] = []

  rawOrders.forEach((item, idx) => {
    if (Array.isArray(item)) {
      const t24 = normalizeTime24(String(item[1] ?? item[0] ?? '09:15'))
      const t12 = String(item[2] || minsToTime12(toMins(t24)))
      const action = String(item[3] || 'BUY').toUpperCase()
      const orderType = String(item[4] || 'Market')
      const contract = String(item[5] || '')
      const qty = Number(item[6] || 0)
      const lots = Number(item[7] || (qty > 0 ? +(qty / lotSize).toFixed(2) : 1))
      const price = Number(item[8] || 0)
      const tradeType = String(item[9] || 'LE').toUpperCase()
      const status = String(item[10] || 'EXECUTED').toUpperCase()
      orders.push([
        Number(item[0]) || idx + 1,
        t24,
        t12,
        action,
        orderType,
        contract,
        qty,
        lots,
        price,
        tradeType,
        status,
      ])
      return
    }

    if (item && typeof item === 'object') {
      const row = item as Record<string, unknown>
      const rawTime = String(
        row.time24 ?? row.time ?? row.time12 ?? row.timestamp ?? '09:15'
      )
      const t24 = normalizeTime24(rawTime)
      const t12 = String(row.time12 || minsToTime12(toMins(t24)))
      const action = String(row.action || row.side || row.type || 'BUY')
        .trim()
        .toUpperCase()
      const orderType = String(row.orderType || row.pricetype || row.order_type || 'Market')
      const contract = String(row.contract || row.symbol || row.instrument || '').trim()
      const rawQty = Number(row.qty ?? row.quantity ?? 0)
      const rawLots = Number(row.lots ?? 0)
      const qty = rawQty > 0 ? rawQty : Math.round((rawLots || 1) * lotSize)
      const lots =
        rawLots > 0 ? rawLots : +(qty / lotSize).toFixed(2)
      const price = Number(row.price ?? row.avgPrice ?? row.average_price ?? 0)
      const rawStatus = String(row.status || row.order_status || 'EXECUTED')
        .trim()
        .toUpperCase()
      const isExec = ['EXECUTED', 'COMPLETE', 'COMPLETED', 'FILLED', 'TRADED'].includes(
        rawStatus
      )
      const status = isExec ? 'EXECUTED' : rawStatus

      let tradeType = String(row.tradeType || row.trade_type || '').trim().toUpperCase()
      if (!tradeType || !['LE', 'LX', 'SE', 'SX'].includes(tradeType)) {
        const upContract = contract.toUpperCase()
        const isPE = upContract.endsWith('PE')
        const prevNet = openNetByContract.get(upContract) || 0
        if (isPE) {
          if (action === 'BUY') {
            tradeType = prevNet < 0 ? 'LX' : 'SE'
            if (isExec) openNetByContract.set(upContract, prevNet + qty)
          } else {
            tradeType = prevNet > 0 ? 'SX' : 'LE'
            if (isExec) openNetByContract.set(upContract, prevNet - qty)
          }
        } else {
          if (action === 'BUY') {
            tradeType = prevNet < 0 ? 'SX' : 'LE'
            if (isExec) openNetByContract.set(upContract, prevNet + qty)
          } else {
            tradeType = prevNet > 0 ? 'LX' : 'SE'
            if (isExec) openNetByContract.set(upContract, prevNet - qty)
          }
        }
      }

      orders.push([
        Number(row.orderNo ?? row.order_no ?? idx + 1),
        t24,
        t12,
        action,
        orderType,
        contract,
        qty,
        lots,
        price,
        tradeType,
        status,
      ])
    }
  })

  orders.sort((a, b) => toMins(a[1]) - toMins(b[1]))
  const psychologyNotes = Array.isArray(obj.psychologyNotes)
    ? (obj.psychologyNotes as PsychologyNoteInput[])
    : []

  return { symbol, exchange, dateISO, lotSize, currencySymbol, orders, psychologyNotes }
}

export async function ingestSessionPayload(payload: {
  meta?: {
    symbol?: string
    exchange?: string
    date?: string
    currencySymbol?: string
    lotSize?: number
  }
  candles: HomeworkCandleTuple[]
  orders?: HomeworkOrderTuple[]
  psychologyNotes?: PsychologyNoteInput[]
}): Promise<HomeworkSessionRecord> {
  if (!payload || !Array.isArray(payload.candles) || !payload.candles.length) {
    throw new Error('Session payload missing candles')
  }
  const meta = payload.meta || {}
  const symbol = canonicalHomeworkSymbol(String(meta.symbol || 'NIFTY'))
  const exchange = String(meta.exchange || inferExchangeForSymbol(symbol)).trim().toUpperCase()
  const dateISO = parseDateToISO(meta.date)
  const id = `${symbol}::${dateISO}`
  const existing = await dbGet(id)

  const cleanCandles: HomeworkCandleTuple[] = payload.candles
    .map((c): HomeworkCandleTuple => {
      const tuple: HomeworkCandleTuple = [
        normalizeTime24(c[0]),
        Number(c[1]),
        Number(c[2]),
        Number(c[3]),
        Number(c[4]),
      ]
      if (c[5] !== undefined) tuple.push(Number(c[5]))
      return tuple
    })
    .filter(
      (c) =>
        Number.isFinite(c[1]) &&
        Number.isFinite(c[2]) &&
        Number.isFinite(c[3]) &&
        Number.isFinite(c[4])
    )
    .sort((a, b) => toMins(a[0]) - toMins(b[0]))

  const useExistingRaw =
    existing &&
    existing.hasRawCandles &&
    Array.isArray(existing.candles) &&
    existing.candles.length >= cleanCandles.length

  const record: HomeworkSessionRecord = {
    id,
    symbol,
    exchange: existing?.exchange || exchange,
    dateISO,
    dateLabel: formatDateLabel(dateISO),
    currencySymbol: meta.currencySymbol || existing?.currencySymbol || '₹',
    lotSize: Number(meta.lotSize) || existing?.lotSize || 65,
    hasRawCandles: useExistingRaw ? true : false,
    candles: useExistingRaw ? existing!.candles : cleanCandles,
    orders: Array.isArray(payload.orders) ? payload.orders : existing?.orders || [],
    psychologyNotes: Array.isArray(payload.psychologyNotes)
      ? payload.psychologyNotes
      : existing?.psychologyNotes || [],
    updatedAt: Date.now(),
  }
  await dbPut(record)
  return record
}

export async function ingestRawMinuteImport(parsed: {
  symbol: string
  byDate: Map<string, Map<string, HomeworkCandleTuple>>
}): Promise<{ symbol: string; daysAdded: number; daysUpgraded: number; totalBars: number; saved: HomeworkSessionRecord[] }> {
  const symbol = canonicalHomeworkSymbol(parsed.symbol) || 'NIFTY'
  const { byDate } = parsed
  let daysAdded = 0
  let daysUpgraded = 0
  let totalBars = 0
  const saved: HomeworkSessionRecord[] = []

  for (const [dateISO, barMap] of byDate.entries()) {
    const candles = Array.from(barMap.values()).sort((a, b) => toMins(a[0]) - toMins(b[0]))
    if (!candles.length) continue
    totalBars += candles.length
    const id = `${symbol}::${dateISO}`
    const existing = await dbGet(id)
    if (existing) {
      existing.candles = candles
      existing.hasRawCandles = true
      existing.updatedAt = Date.now()
      await dbPut(existing)
      saved.push(existing)
      daysUpgraded++
    } else {
      const rec: HomeworkSessionRecord = {
        id,
        symbol,
        exchange: inferExchangeForSymbol(symbol),
        dateISO,
        dateLabel: formatDateLabel(dateISO),
        currencySymbol: '₹',
        lotSize: 65,
        hasRawCandles: true,
        candles,
        orders: [],
        psychologyNotes: [],
        updatedAt: Date.now(),
      }
      await dbPut(rec)
      saved.push(rec)
      daysAdded++
    }
  }
  return { symbol, daysAdded, daysUpgraded, totalBars, saved }
}

export async function createDemoSessions(): Promise<HomeworkSessionRecord[]> {
  const sym = 'NIFTY 50 (DEMO)'
  const mkDay = (_dateISO: string, startPrice: number, seed: number, dayShift: number) => {
    const candles: HomeworkCandleTuple[] = []
    let p = startPrice
    let s = seed
    const rand = () => {
      s = (s * 1664525 + 1013904223) % 4294967296
      return s / 4294967296
    }
    for (let i = 0; i < 375; i++) {
      const mins = 555 + i
      const drift =
        Math.sin((i + dayShift) / 38) * 1.4 + (i > 220 && dayShift === 0 ? -0.9 : 0.35)
      const vol = i < 30 || i > 320 ? 14 : 8.5
      const o = p
      const chg = (rand() - 0.49) * vol + drift
      const c = +(o + chg).toFixed(1)
      const h = +(Math.max(o, c) + rand() * vol * 0.65).toFixed(1)
      const l = +(Math.min(o, c) - rand() * vol * 0.65).toFixed(1)
      candles.push([minsToTime24(mins), +o.toFixed(1), h, l, c])
      p = c
    }
    return candles
  }

  const d1Candles = mkDay('2026-11-26', 25840, 4219, 0)
  const d2Candles = mkDay('2026-11-27', d1Candles[d1Candles.length - 1][4] + 22, 9183, 55)

  const r1 = await ingestSessionPayload({
    meta: { symbol: sym, exchange: 'NSE_INDEX', date: '26 Nov 2026', currencySymbol: '₹', lotSize: 65 },
    candles: d1Candles,
    orders: [
      [1, '09:24', '09:24 AM', 'BUY', 'Limit', '25850 CE', 130, 2, 182.5, 'LE', 'EXECUTED'],
      [2, '09:34', '09:34 AM', 'SELL', 'Limit', '25850 CE', 130, 2, 209.0, 'LX', 'CANCELLED'],
      [3, '09:36', '09:36 AM', 'SELL', 'Market', '25850 CE', 130, 2, 203.2, 'LX', 'EXECUTED'],
      [4, '10:18', '10:18 AM', 'BUY', 'Market', '25900 PE', 130, 2, 165.4, 'SE', 'EXECUTED'],
      [5, '10:25', '10:25 AM', 'BUY', 'Market', '25900 PE', 195, 3, 148.0, 'SE', 'EXECUTED'],
      [6, '10:39', '10:39 AM', 'SELL', 'SL', '25900 PE', 325, 5, 134.5, 'SX', 'EXECUTED'],
      [7, '10:40', '10:40 AM', 'BUY', 'Market', '25900 CE', 260, 4, 178.0, 'LE', 'EXECUTED'],
      [8, '10:48', '10:48 AM', 'SELL', 'Market', '25900 CE', 260, 4, 169.5, 'LX', 'EXECUTED'],
      [9, '13:15', '01:15 PM', 'BUY', 'Limit', '25800 PE', 130, 2, 154.0, 'SE', 'EXECUTED'],
      [10, '13:34', '01:34 PM', 'SELL', 'Limit', '25800 PE', 130, 2, 186.4, 'SX', 'EXECUTED'],
    ],
    psychologyNotes: [
      {
        id: 'd1-1',
        tag: 'A-GAME COMPOSURE',
        tone: 'green',
        title: 'Clean morning breakout with patient Limit entry',
        window: '09:24 - 09:36',
        startTime: '09:24',
        endTime: '09:36',
        body: 'Entered 2L on Limit pullback above EMA9, cancelled greedy target at 209 and locked +20.7 pts decisively when momentum stalled.',
      },
      {
        id: 'd1-2',
        tag: 'AVERAGING & REVENGE',
        tone: 'red',
        title: 'Added 3L into losing Put then flipped within 1 minute',
        window: '10:18 - 10:48',
        startTime: '10:18',
        endTime: '10:48',
        body: 'Averaged down from 2L to 5L against trend on 25900 PE, then immediately revenge-flipped into 4L Calls 1 minute after stopping out.',
      },
    ],
  })

  const r2 = await ingestSessionPayload({
    meta: { symbol: sym, exchange: 'NSE_INDEX', date: '27 Nov 2026', currencySymbol: '₹', lotSize: 65 },
    candles: d2Candles,
    orders: [
      [1, '09:20', '09:20 AM', 'BUY', 'Limit', '25900 CE', 130, 2, 194.0, 'LE', 'CANCELLED'],
      [2, '09:22', '09:22 AM', 'BUY', 'Market', '25900 CE', 130, 2, 201.5, 'LE', 'EXECUTED'],
      [3, '09:38', '09:38 AM', 'SELL', 'Limit', '25900 CE', 130, 2, 228.0, 'LX', 'EXECUTED'],
      [4, '11:12', '11:12 AM', 'BUY', 'Limit', '25950 PE', 130, 2, 158.2, 'SE', 'EXECUTED'],
      [5, '11:24', '11:24 AM', 'SELL', 'SL', '25950 PE', 130, 2, 149.8, 'SX', 'EXECUTED'],
      [6, '14:05', '02:05 PM', 'BUY', 'Limit', '25950 CE', 195, 3, 174.5, 'LE', 'EXECUTED'],
      [7, '14:26', '02:26 PM', 'SELL', 'Limit', '25950 CE', 195, 3, 204.2, 'LX', 'EXECUTED'],
    ],
    psychologyNotes: [
      {
        id: 'd2-1',
        tag: 'IMPATIENCE / CHASE',
        tone: 'amber',
        title: 'Cancelled Limit at 194 and chased Market at 201.50',
        window: '09:20 - 09:38',
        startTime: '09:20',
        endTime: '09:38',
        body: 'Trade still worked for +26.5 pts, but abandoning the planned Limit level gave up 7.5 pts of unnecessary slippage.',
      },
      {
        id: 'd2-2',
        tag: 'DISCIPLINED EXIT',
        tone: 'sky',
        title: 'Respected fixed SL without averaging, then caught afternoon trend',
        window: '11:12 - 14:26',
        startTime: '11:12',
        endTime: '14:26',
        body: 'Accepted a clean -8.4 pt loss on 25950 PE with zero revenge re-entry, staying calm for the 14:05 structured breakout.',
      },
    ],
  })

  return [r1, r2]
}

// =========================================================================
// INDICATORS & CONTINUOUS TIMELINE ENGINE
// =========================================================================

function computeMA(
  values: number[],
  period: number,
  type: 'EMA' | 'SMA',
  bars: ChartBar[],
  continuous: boolean
): number[] {
  const n = values.length
  const out = new Array<number>(n)
  if (!n) return out
  const p = Math.max(1, Math.round(period))
  if (type === 'SMA') {
    let sum = 0
    let count = 0
    for (let i = 0; i < n; i++) {
      if (!continuous && bars[i].isDayStart) {
        sum = 0
        count = 0
      }
      sum += values[i]
      count++
      if (count > p) {
        sum -= values[i - p]
        count = p
      }
      out[i] = sum / count
    }
  } else {
    const k = 2 / (p + 1)
    let prev = values[0]
    for (let i = 0; i < n; i++) {
      if (i === 0 || (!continuous && bars[i].isDayStart)) {
        prev = values[i]
      } else {
        prev = values[i] * k + prev * (1 - k)
      }
      out[i] = prev
    }
  }
  return out
}

function computeStochastic(
  bars: ChartBar[],
  kPeriod: number,
  smoothK: number,
  dPeriod: number,
  continuous: boolean
): { k: number[]; d: number[] } {
  const n = bars.length
  const rawK = new Array<number>(n)
  let segStart = 0
  for (let i = 0; i < n; i++) {
    if (!continuous && bars[i].isDayStart) segStart = i
    const start = Math.max(segStart, i - kPeriod + 1)
    let hh = -Infinity
    let ll = Infinity
    for (let j = start; j <= i; j++) {
      if (bars[j].h > hh) hh = bars[j].h
      if (bars[j].l < ll) ll = bars[j].l
    }
    const span = hh - ll
    rawK[i] = span > 1e-6 ? ((bars[i].c - ll) / span) * 100 : 50
  }
  const kLine = computeMA(rawK, smoothK, 'SMA', bars, continuous)
  const dLine = computeMA(kLine, dPeriod, 'SMA', bars, continuous)
  return { k: kLine, d: dLine }
}

function computeRSI(bars: ChartBar[], len: number, continuous: boolean): number[] {
  const n = bars.length
  const out = new Array<number>(n).fill(50)
  if (n < 2) return out
  const p = Math.max(2, Math.round(len))
  let avgGain = 0
  let avgLoss = 0
  let segCount = 0
  for (let i = 1; i < n; i++) {
    if (!continuous && bars[i].isDayStart) {
      avgGain = 0
      avgLoss = 0
      segCount = 0
      out[i] = 50
      continue
    }
    const diff = bars[i].c - bars[i - 1].c
    const gain = diff > 0 ? diff : 0
    const loss = diff < 0 ? -diff : 0
    segCount++
    if (segCount <= p) {
      avgGain += gain / p
      avgLoss += loss / p
      if (segCount < p) {
        const g = avgGain * (p / segCount)
        const l = avgLoss * (p / segCount)
        out[i] = l === 0 ? (g === 0 ? 50 : 100) : 100 - 100 / (1 + g / l)
      } else {
        out[i] =
          avgLoss === 0 ? (avgGain === 0 ? 50 : 100) : 100 - 100 / (1 + avgGain / avgLoss)
      }
    } else {
      avgGain = (avgGain * (p - 1) + gain) / p
      avgLoss = (avgLoss * (p - 1) + loss) / p
      out[i] = avgLoss === 0 ? (avgGain === 0 ? 50 : 100) : 100 - 100 / (1 + avgGain / avgLoss)
    }
  }
  return out
}

export function buildContinuousTimeline(
  allSessions: HomeworkSessionRecord[],
  activeSymbol: string,
  prefs: HomeworkPrefs
): TimelineData {
  const sessions = allSessions
    .filter((s) => s.symbol === activeSymbol)
    .sort((a, b) => a.dateISO.localeCompare(b.dateISO))

  const bars: ChartBar[] = []
  const dayBounds: DayBound[] = []
  const dayMap = new Map<string, DayBound>()
  const orders: ParsedOrder[] = []
  const ordersByBar = new Map<number, ParsedOrder[]>()
  const roundTrips: RoundTrip[] = []
  const psyNotes: MappedPsyNote[] = []

  if (!sessions.length) {
    return {
      symbolSessions: [],
      curr: '₹',
      lotSize: 65,
      bars,
      dayBounds,
      dayMap,
      orders,
      ordersByBar,
      roundTrips,
      psyNotes,
      maSeries: [],
      ema21Ref: [],
      stoch: { k: [], d: [] },
      rsi: [],
    }
  }

  const latest = sessions[sessions.length - 1]
  const curr = latest.currencySymbol || '₹'
  const lotSize = latest.lotSize || 65
  const tf = Math.max(1, Number(prefs.timeframe) || 1)

  sessions.forEach((sess) => {
    const rawCandles = (sess.candles || [])
      .slice()
      .sort((a, b) => toMins(a[0]) - toMins(b[0]))
    const dateLabel = formatDateLabel(sess.dateISO)
    const shortDate = formatShortDate(sess.dateISO)

    if (!rawCandles.length) {
      const bound: DayBound = {
        dateISO: sess.dateISO,
        dateLabel,
        shortDate,
        startIdx: Math.max(0, bars.length - 1),
        endIdx: Math.max(0, bars.length - 1),
        session: sess,
      }
      dayBounds.push(bound)
      dayMap.set(sess.dateISO, bound)
      return
    }

    const dayStartIdx = bars.length
    const firstMin = toMins(rawCandles[0][0])
    const anchorMin = firstMin >= 555 && firstMin <= 560 ? 555 : firstMin

    let curBucket: number | null = null
    let curBar: ChartBar | null = null

    for (let i = 0; i < rawCandles.length; i++) {
      const c = rawCandles[i]
      const m = toMins(c[0])
      const bKey = tf === 1 ? m : Math.floor((m - anchorMin) / tf)
      if (bKey !== curBucket || !curBar) {
        const barMins = tf === 1 ? m : anchorMin + bKey * tf
        curBar = {
          idx: bars.length,
          dateISO: sess.dateISO,
          dateLabel,
          shortDate,
          time24: minsToTime24(barMins),
          mins: barMins,
          o: Number(c[1]),
          h: Number(c[2]),
          l: Number(c[3]),
          c: Number(c[4]),
          v: Number(c[5] || 0),
          isDayStart: bars.length === dayStartIdx,
          sessionId: sess.id,
        }
        bars.push(curBar)
        curBucket = bKey
      } else {
        if (Number(c[2]) > curBar.h) curBar.h = Number(c[2])
        if (Number(c[3]) < curBar.l) curBar.l = Number(c[3])
        curBar.c = Number(c[4])
        curBar.v += Number(c[5] || 0)
      }
    }

    const bound: DayBound = {
      dateISO: sess.dateISO,
      dateLabel,
      shortDate,
      startIdx: dayStartIdx,
      endIdx: bars.length - 1,
      session: sess,
    }
    dayBounds.push(bound)
    dayMap.set(sess.dateISO, bound)
  })

  const resolveBarIdx = (dateISO: string, time24: string): number => {
    const b = dayMap.get(dateISO)
    if (!b || !bars.length || !b.session.candles?.length) return 0
    const target = toMins(time24)
    let best = b.startIdx
    for (let i = b.startIdx; i <= b.endIdx; i++) {
      if (bars[i] && bars[i].mins <= target) best = i
      else break
    }
    return best
  }

  const closes = bars.map((b) => b.c)
  const cont = !!prefs.continuousIndicators
  const maSeries: Array<{ cfg: MaConfig; values: number[] }> = prefs.mas.map((cfg) => ({
    cfg,
    values: computeMA(closes, cfg.period, cfg.type, bars, cont),
  }))
  const ema21Ref = computeMA(closes, 21, 'EMA', bars, cont)
  const stoch = computeStochastic(
    bars,
    prefs.stoch.k,
    prefs.stoch.smooth,
    prefs.stoch.d,
    cont
  )
  const rsi = computeRSI(bars, prefs.rsi.len, cont)

  let uidCounter = 1
  let rtCounter = 1

  dayBounds.forEach((bound) => {
    const sess = bound.session
    const lotSz = sess.lotSize || lotSize || 65
    const sessOrders: ParsedOrder[] = []

    ;(sess.orders || []).forEach((o) => {
      const rawStatus = String(o[10] || 'EXECUTED').toUpperCase()
      const isExec =
        rawStatus === 'EXECUTED' ||
        rawStatus === 'COMPLETE' ||
        rawStatus === 'COMPLETED' ||
        rawStatus === 'FILLED'
      const t24 = normalizeTime24(o[1])
      const t12 = o[2] || minsToTime12(toMins(t24))
      const bIdx = resolveBarIdx(sess.dateISO, t24)
      const ttRaw = String(o[9] || 'LE').toUpperCase()
      const tradeType: TradeType =
        ttRaw === 'LX' || ttRaw === 'SE' || ttRaw === 'SX' ? ttRaw : 'LE'

      const ord: ParsedOrder = {
        uid: uidCounter++,
        dateISO: sess.dateISO,
        dateLabel: bound.dateLabel,
        shortDate: bound.shortDate,
        time24: t24,
        time12: t12,
        mins: toMins(t24),
        action: String(o[3] || 'BUY').toUpperCase(),
        orderType: String(o[4] || 'Market'),
        contract: String(o[5] || ''),
        qty: Number(o[6] || 0),
        lots: Number(o[7] || Number(o[6] || 0) / lotSz || 1),
        price: Number(o[8] || 0),
        tradeType,
        status: isExec ? 'EXECUTED' : rawStatus,
        cancelled: !isExec,
        barIdx: bIdx,
      }
      orders.push(ord)
      sessOrders.push(ord)
      if (!ordersByBar.has(bIdx)) ordersByBar.set(bIdx, [])
      ordersByBar.get(bIdx)!.push(ord)
    })

    const openByContract = new Map<
      string,
      {
        contract: string
        direction: 'LONG' | 'SHORT'
        posQty: number
        peakQty: number
        buyQty: number
        buyVal: number
        sellQty: number
        sellVal: number
        orders: ParsedOrder[]
        entryLegs: number
        averagedDown: boolean
        firstEntryPrice: number
        entryOrderType: string
        isRevenge: boolean
        startIdx: number
        startTime24: string
        startMins: number
      }
    >()
    let lastLossExitMins: number | null = null

    sessOrders
      .filter((o) => !o.cancelled)
      .forEach((o) => {
        if (!openByContract.has(o.contract)) {
          const dir = o.tradeType === 'LE' || o.tradeType === 'LX' ? 'LONG' : 'SHORT'
          const isRevenge =
            lastLossExitMins !== null &&
            o.mins - lastLossExitMins >= 0 &&
            o.mins - lastLossExitMins <= 2
          openByContract.set(o.contract, {
            contract: o.contract,
            direction: dir,
            posQty: 0,
            peakQty: 0,
            buyQty: 0,
            buyVal: 0,
            sellQty: 0,
            sellVal: 0,
            orders: [],
            entryLegs: 0,
            averagedDown: false,
            firstEntryPrice: o.price,
            entryOrderType: o.orderType,
            isRevenge,
            startIdx: o.barIdx,
            startTime24: o.time24,
            startMins: o.mins,
          })
        }
        const st = openByContract.get(o.contract)!
        const prevAbs = Math.abs(st.posQty)
        st.orders.push(o)
        if (o.action === 'BUY') {
          st.posQty += o.qty
          st.buyQty += o.qty
          st.buyVal += o.qty * o.price
        } else {
          st.posQty -= o.qty
          st.sellQty += o.qty
          st.sellVal += o.qty * o.price
        }
        const newAbs = Math.abs(st.posQty)
        if (newAbs > prevAbs) {
          st.entryLegs++
          if (st.entryLegs > 1) {
            const isBuyOpen = st.orders[0].action === 'BUY'
            if (
              (isBuyOpen && o.price < st.firstEntryPrice) ||
              (!isBuyOpen && o.price > st.firstEntryPrice)
            ) {
              st.averagedDown = true
            }
          }
        }
        if (newAbs > st.peakQty) st.peakQty = newAbs

        if (st.posQty === 0) {
          const pnl = +(st.sellVal - st.buyVal).toFixed(2)
          const entryQty = st.buyQty || st.sellQty || 1
          const avgEntry = st.buyQty ? st.buyVal / st.buyQty : 0
          const avgExit = st.sellQty ? st.sellVal / st.sellQty : 0
          const duration = Math.max(0, o.mins - st.startMins)

          const entryBar = bars[st.startIdx] || bars[0]
          const ema21AtEntry = entryBar ? ema21Ref[st.startIdx] ?? entryBar.c : 0
          const withEma = entryBar
            ? st.direction === 'LONG'
              ? entryBar.c >= ema21AtEntry
              : entryBar.c <= ema21AtEntry
            : true
          const stochAtEntry = stoch.k[st.startIdx] ?? 50
          const stochZone = stochAtEntry < 20 ? 'OS' : stochAtEntry > 80 ? 'OB' : 'MID'

          let mfe = 0
          let mae = 0
          if (entryBar) {
            const entryUnderlying = entryBar.c
            for (let bi = st.startIdx; bi <= o.barIdx; bi++) {
              const b = bars[bi]
              if (!b) continue
              if (st.direction === 'LONG') {
                mfe = Math.max(mfe, b.h - entryUnderlying)
                mae = Math.max(mae, entryUnderlying - b.l)
              } else {
                mfe = Math.max(mfe, entryUnderlying - b.l)
                mae = Math.max(mae, b.h - entryUnderlying)
              }
            }
          }

          if (pnl < 0) lastLossExitMins = o.mins
          else lastLossExitMins = null

          roundTrips.push({
            id: rtCounter++,
            dateISO: sess.dateISO,
            dateLabel: bound.dateLabel,
            shortDate: bound.shortDate,
            weekday: getWeekdayName(sess.dateISO),
            contract: st.contract,
            direction: st.direction,
            startIdx: st.startIdx,
            endIdx: o.barIdx,
            startTime24: st.startTime24,
            endTime24: o.time24,
            startMins: st.startMins,
            endMins: o.mins,
            duration,
            legs: st.orders.length,
            entryLegs: st.entryLegs,
            averagedDown: st.averagedDown,
            scaledIn: st.entryLegs > 1,
            isRevenge: st.isRevenge,
            entryOrderType: st.entryOrderType,
            totalQty: entryQty,
            totalLots: +(entryQty / lotSz).toFixed(2),
            peakLots: +(st.peakQty / lotSz).toFixed(2),
            avgEntry,
            avgExit,
            pnl,
            cumPnl: 0,
            withEma,
            stochZone,
            mfe: +mfe.toFixed(1),
            mae: +mae.toFixed(1),
            orders: st.orders.slice(),
          })
          openByContract.delete(o.contract)
        }
      })

    ;(sess.psychologyNotes || []).forEach((n, idx) => {
      const toneKey: NoteTone = n.tone && TONE_STYLES[n.tone] ? n.tone : 'sky'
      const tone = TONE_STYLES[toneKey]
      const startTime = normalizeTime24(n.startTime || '09:15')
      const endTime = normalizeTime24(n.endTime || n.startTime || '15:29')
      const sIdx = resolveBarIdx(sess.dateISO, startTime)
      const eIdx = resolveBarIdx(sess.dateISO, endTime)
      psyNotes.push({
        uid: `${sess.dateISO}_${n.id || idx}`,
        rawId: String(n.id || idx),
        sessionId: sess.id,
        dateISO: sess.dateISO,
        dateLabel: bound.dateLabel,
        shortDate: bound.shortDate,
        tag: String(n.tag || 'BEHAVIOR').toUpperCase(),
        tone: toneKey,
        badgeStyle: tone.badge,
        zoneColor: tone.zone,
        borderColor: tone.border,
        title: n.title || 'Session Note',
        window: n.window || `${startTime} - ${endTime}`,
        startTime,
        endTime,
        startIdx: Math.min(sIdx, eIdx),
        endIdx: Math.max(sIdx, eIdx),
        body: n.body || '',
      })
    })
  })

  let cum = 0
  roundTrips.forEach((rt) => {
    cum = +(cum + rt.pnl).toFixed(2)
    rt.cumPnl = cum
  })

  return {
    symbolSessions: sessions,
    curr,
    lotSize,
    bars,
    dayBounds,
    dayMap,
    orders,
    ordersByBar,
    roundTrips,
    psyNotes,
    maSeries,
    ema21Ref,
    stoch,
    rsi,
  }
}

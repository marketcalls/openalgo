export type TradeType = 'LE' | 'LX' | 'SE' | 'SX'
export type NoteTone = 'green' | 'red' | 'amber' | 'sky' | 'indigo'
export type ScaleMode = 'linear' | 'log' | 'percent'
export type PanelScope = 'day' | 'visible' | 'all'
export type SidebarTab = 'orders' | 'roundtrips' | 'pnl' | 'psychology'
export type OrderFilterType = 'ALL' | 'LE' | 'LX' | 'SE' | 'SX' | 'CANCELLED'

/** ["HH:MM", open, high, low, close, volume?] */
export type HomeworkCandleTuple = [string, number, number, number, number, number?]

/**
 * [orderNo, "HH:MM", "hh:mm AM/PM", "BUY"|"SELL", "Market"|"Limit"|"SL",
 *  "contract", qty, lots, price, "LE"|"LX"|"SE"|"SX", "EXECUTED"|"CANCELLED"]
 */
export type HomeworkOrderTuple = [
  number,
  string,
  string,
  string,
  string,
  string,
  number,
  number,
  number,
  string,
  string,
]

export interface PsychologyNoteInput {
  id: string
  tag: string
  tone: NoteTone
  title: string
  window?: string
  startTime: string
  endTime: string
  body: string
}

export interface HomeworkSessionRecord {
  id: string
  symbol: string
  exchange?: string
  dateISO: string
  dateLabel: string
  currencySymbol: string
  lotSize: number
  hasRawCandles: boolean
  candles: HomeworkCandleTuple[]
  orders: HomeworkOrderTuple[]
  psychologyNotes: PsychologyNoteInput[]
  updatedAt: number
}

export interface MaConfig {
  id: string
  type: 'EMA' | 'SMA'
  period: number
  color: string
  width: number
  visible: boolean
}

export interface HomeworkPrefs {
  sidebarWidth: number
  sidebarOpen: boolean
  oscHeightFrac: number
  timeframe: number
  scaleMode: ScaleMode
  continuousIndicators: boolean
  autoDownloadCandles: boolean
  mas: MaConfig[]
  stoch: { visible: boolean; k: number; smooth: number; d: number; ob: number; os: number }
  rsi: { visible: boolean; len: number; ob: number; os: number; color: string }
  markers: Record<TradeType, boolean>
  showCancelled: boolean
  markerScale: number
  gridAlpha: number
  bullColor: string
  bearColor: string
  showSessionBreaks: boolean
  showZones: boolean
  chargesPerOrder: number
  lastSymbol: string
  chartInterval?: string
  chartType?: string
  volumeVisible?: boolean
  railVisible?: boolean
}

export interface ChartBar {
  idx: number
  dateISO: string
  dateLabel: string
  shortDate: string
  time24: string
  mins: number
  o: number
  h: number
  l: number
  c: number
  v: number
  isDayStart: boolean
  sessionId: string
}

export interface DayBound {
  dateISO: string
  dateLabel: string
  shortDate: string
  startIdx: number
  endIdx: number
  session: HomeworkSessionRecord
}

export interface ParsedOrder {
  uid: number
  dateISO: string
  dateLabel: string
  shortDate: string
  time24: string
  time12: string
  mins: number
  action: string
  orderType: string
  contract: string
  qty: number
  lots: number
  price: number
  tradeType: TradeType
  status: string
  cancelled: boolean
  barIdx: number
}

export interface RoundTrip {
  id: number
  dateISO: string
  dateLabel: string
  shortDate: string
  weekday: string
  contract: string
  direction: 'LONG' | 'SHORT'
  startIdx: number
  endIdx: number
  startTime24: string
  endTime24: string
  startMins: number
  endMins: number
  duration: number
  legs: number
  entryLegs: number
  averagedDown: boolean
  scaledIn: boolean
  isRevenge: boolean
  entryOrderType: string
  totalQty: number
  totalLots: number
  peakLots: number
  avgEntry: number
  avgExit: number
  pnl: number
  cumPnl: number
  withEma: boolean
  stochZone: 'OS' | 'MID' | 'OB'
  mfe: number
  mae: number
  orders: ParsedOrder[]
}

export interface MappedPsyNote {
  uid: string
  rawId: string
  sessionId: string
  dateISO: string
  dateLabel: string
  shortDate: string
  tag: string
  tone: NoteTone
  badgeStyle: { background: string; color: string; borderColor: string }
  zoneColor: string
  borderColor: string
  title: string
  window: string
  startTime: string
  endTime: string
  startIdx: number
  endIdx: number
  body: string
}

export interface TimelineData {
  symbolSessions: HomeworkSessionRecord[]
  curr: string
  lotSize: number
  bars: ChartBar[]
  dayBounds: DayBound[]
  dayMap: Map<string, DayBound>
  orders: ParsedOrder[]
  ordersByBar: Map<number, ParsedOrder[]>
  roundTrips: RoundTrip[]
  psyNotes: MappedPsyNote[]
  maSeries: Array<{ cfg: MaConfig; values: number[] }>
  ema21Ref: number[]
  stoch: { k: number[]; d: number[] }
  rsi: number[]
}

export interface PnlBucket {
  key: string
  label: string
  rts: RoundTrip[]
}

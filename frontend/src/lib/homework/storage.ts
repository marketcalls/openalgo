import type { HomeworkPrefs, HomeworkSessionRecord } from './types'

const DB_NAME = 'TradingHomeworkVaultDB'
const DB_VER = 1
const STORE_NAME = 'sessions'
const PREFS_KEY = 'thp_prefs_v2'
const WIDGET_STATE_BACKUP_KEY = 'thp_widget_state_v1'

export function getDefaultPrefs(): HomeworkPrefs {
  return {
    sidebarWidth: 390,
    sidebarOpen: true,
    oscHeightFrac: 0.25,
    timeframe: 1,
    scaleMode: 'linear',
    continuousIndicators: true,
    autoDownloadCandles: true,
    mas: [
      { id: 'ma_9', type: 'EMA', period: 9, color: '#26a69a', width: 1.25, visible: true },
      { id: 'ma_21', type: 'EMA', period: 21, color: '#ff9800', width: 1.25, visible: true },
      { id: 'ma_50', type: 'EMA', period: 50, color: '#00bcd4', width: 1.25, visible: true },
      { id: 'ma_200', type: 'EMA', period: 200, color: '#a3a3a3', width: 1.5, visible: true },
    ],
    stoch: { visible: true, k: 14, smooth: 3, d: 3, ob: 80, os: 20 },
    rsi: { visible: false, len: 14, ob: 70, os: 30, color: '#c084fc' },
    markers: { LE: true, LX: true, SE: true, SX: true },
    showCancelled: true,
    markerScale: 1.0,
    gridAlpha: 0.09,
    bullColor: '#26a69a',
    bearColor: '#ef5350',
    showSessionBreaks: true,
    showZones: true,
    chargesPerOrder: 0,
    lastSymbol: '',
    chartInterval: '1m',
    chartType: 'candlestick',
    volumeVisible: false,
    railVisible: true,
  }
}

export function loadPrefs(): HomeworkPrefs {
  const def = getDefaultPrefs()
  try {
    const raw = localStorage.getItem(PREFS_KEY)
    if (!raw) return def
    const p = JSON.parse(raw)
    return {
      ...def,
      ...p,
      stoch: { ...def.stoch, ...(p.stoch || {}) },
      rsi: { ...def.rsi, ...(p.rsi || {}) },
      markers: { ...def.markers, ...(p.markers || {}) },
      mas: Array.isArray(p.mas) && p.mas.length ? p.mas : def.mas,
    }
  } catch {
    return def
  }
}

export function savePrefs(prefs: HomeworkPrefs): void {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs))
  } catch {
    // Ignore storage quota errors
  }
}

export function loadWidgetStateBackup(): Record<string, unknown> | null {
  try {
    const raw = localStorage.getItem(WIDGET_STATE_BACKUP_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null
  } catch {
    return null
  }
}

export function saveWidgetStateBackup(state: unknown): void {
  try {
    if (!state || typeof state !== 'object') return
    localStorage.setItem(WIDGET_STATE_BACKUP_KEY, JSON.stringify(state))
  } catch {
    // Ignore storage quota errors
  }
}

let dbInstance: IDBDatabase | null = null

function openDB(): Promise<IDBDatabase> {
  if (dbInstance) return Promise.resolve(dbInstance)
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VER)
    req.onupgradeneeded = (e) => {
      const db = (e.target as IDBOpenDBRequest).result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const st = db.createObjectStore(STORE_NAME, { keyPath: 'id' })
        st.createIndex('symbol', 'symbol', { unique: false })
        st.createIndex('dateISO', 'dateISO', { unique: false })
      }
    }
    req.onsuccess = (e) => {
      dbInstance = (e.target as IDBOpenDBRequest).result
      resolve(dbInstance)
    }
    req.onerror = (e) => reject((e.target as IDBOpenDBRequest).error)
  })
}

export async function dbGetAll(): Promise<HomeworkSessionRecord[]> {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).getAll()
    req.onsuccess = () => resolve((req.result as HomeworkSessionRecord[]) || [])
    req.onerror = () => reject(req.error)
  })
}

export async function dbGet(id: string): Promise<HomeworkSessionRecord | null> {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).get(id)
    req.onsuccess = () => resolve((req.result as HomeworkSessionRecord) || null)
    req.onerror = () => reject(req.error)
  })
}

export async function dbPut(record: HomeworkSessionRecord): Promise<void> {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).put(record)
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error)
  })
}

export async function dbDelete(id: string): Promise<void> {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).delete(id)
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error)
  })
}

export async function dbClear(): Promise<void> {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).clear()
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error)
  })
}

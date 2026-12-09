import { useEffect, useRef, useState } from 'react'
import type { HomeworkSymbolOption, TodayTradeGroup } from '@/api/homework'
import { MARKER_COLORS, formatDateLabel, parseDateToISO } from '@/lib/homework/parser'
import type { HomeworkPrefs, HomeworkSessionRecord, TradeType } from '@/lib/homework/types'

interface SettingsModalProps {
  open: boolean
  prefs: HomeworkPrefs
  onClose: () => void
  onUpdatePrefs: (updater: (prev: HomeworkPrefs) => HomeworkPrefs, rebuildTimeline?: boolean) => void
  onResetDefaults: () => void
}

export function HomeworkSettingsModal({
  open,
  prefs,
  onClose,
  onUpdatePrefs,
  onResetDefaults,
}: SettingsModalProps) {
  if (!open) return null

  return (
    <div
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      className="fixed inset-0 z-60 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
    >
      <div className="w-full max-w-[520px] max-h-[88vh] bg-[#0a0a0a] border border-[#3a3a3a] rounded-xl flex flex-col overflow-hidden shadow-2xl">
        <div className="flex items-center justify-between px-4 py-3 border-b border-[#262626] bg-[#121212]">
          <h3 className="text-[13.5px] font-semibold text-white">
            Homework Markers &amp; Sync Settings
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="px-2 py-1 rounded bg-[#191919] border border-[#262626] text-neutral-300 hover:text-white cursor-pointer"
          >
            ✕
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3.5 text-xs">
          {/* OpenAlgo Integration Behavior */}
          <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212]">
            <div className="text-[10.5px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
              OpenAlgo &amp; Historify Integration
            </div>
            <label className="flex items-center justify-between gap-2 cursor-pointer text-neutral-200">
              <span>Auto-download missing 1m candles via Historify when a day has no bars</span>
              <input
                type="checkbox"
                checked={!!prefs.autoDownloadCandles}
                onChange={(e) =>
                  onUpdatePrefs((p) => ({ ...p, autoDownloadCandles: e.target.checked }), false)
                }
              />
            </label>
          </div>

          {/* Trade Markers & Zones */}
          <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212]">
            <div className="text-[10.5px] uppercase tracking-wider text-neutral-500 font-semibold mb-2">
              Trade Markers &amp; Zones
            </div>
            <div className="flex flex-wrap gap-1.5 mb-3">
              {(['LE', 'LX', 'SE', 'SX'] as TradeType[]).map((mk) => {
                const icon = mk === 'LE' || mk === 'SX' ? '▲' : '▼'
                const on = !!prefs.markers[mk]
                return (
                  <button
                    key={mk}
                    type="button"
                    onClick={() =>
                      onUpdatePrefs((p) => ({
                        ...p,
                        markers: { ...p.markers, [mk]: !p.markers[mk] },
                      }))
                    }
                    style={{ color: on ? MARKER_COLORS[mk] : '#525252' }}
                    className={`px-2.5 py-1 rounded border text-[11px] font-medium cursor-pointer ${
                      on
                        ? 'bg-[#262626] border-[#525252]'
                        : 'bg-[#0a0a0a] border-[#262626]'
                    }`}
                  >
                    {icon} {mk}
                  </button>
                )
              })}
              <button
                type="button"
                onClick={() =>
                  onUpdatePrefs((p) => ({ ...p, showCancelled: !p.showCancelled }))
                }
                className={`px-2.5 py-1 rounded border text-[11px] font-medium cursor-pointer ${
                  prefs.showCancelled
                    ? 'bg-[#262626] border-[#525252] text-white'
                    : 'bg-[#0a0a0a] border-[#262626] text-neutral-500'
                }`}
              >
                Ghost Cancelled
              </button>
            </div>
            <div className="flex items-center justify-between py-1">
              <span className="text-neutral-300">Marker Size</span>
              <div className="flex items-center gap-2">
                <input
                  type="range"
                  min={0.7}
                  max={1.6}
                  step={0.1}
                  value={prefs.markerScale}
                  onChange={(e) =>
                    onUpdatePrefs((p) => ({ ...p, markerScale: Number(e.target.value) }))
                  }
                  className="w-28 accent-white"
                />
                <span className="font-mono w-8 text-right text-neutral-300">
                  {Number(prefs.markerScale).toFixed(1)}x
                </span>
              </div>
            </div>
            <div className="flex items-center justify-between py-1.5 flex-wrap gap-2">
              <label className="flex items-center gap-1.5 cursor-pointer text-neutral-300">
                <input
                  type="checkbox"
                  checked={!!prefs.showZones}
                  onChange={(e) =>
                    onUpdatePrefs((p) => ({ ...p, showZones: e.target.checked }))
                  }
                />
                Round-Trip &amp; Psychology Highlight Zones
              </label>
            </div>
            <p className="mt-2 pt-2 border-t border-[#1c1c1c] text-[11px] text-neutral-500">
              Indicators, candle colors, gridlines, and timezone are controlled directly via
              OpenAlgoChart&apos;s toolbar (Indicators &amp; Chart Settings).
            </p>
          </div>
        </div>

        <div className="flex items-center justify-between px-4 py-2.5 border-t border-[#262626] bg-[#121212]">
          <button
            type="button"
            onClick={onResetDefaults}
            className="px-3 py-1.5 rounded bg-[#191919] border border-[#262626] text-neutral-300 hover:text-white text-xs cursor-pointer"
          >
            Reset Defaults
          </button>
          <button
            type="button"
            onClick={onClose}
            className="px-3.5 py-1.5 rounded bg-white text-black font-semibold text-xs hover:bg-neutral-200 cursor-pointer"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  )
}

interface VaultModalProps {
  open: boolean
  initialTab?: 'files' | 'tradesJson' | 'sync' | 'historify'
  allSessions: HomeworkSessionRecord[]
  symbolOptions: HomeworkSymbolOption[]
  activeSymbol: string
  activeDateISO: string
  onClose: () => void
  onImportFiles: (
    files: FileList | File[],
    csvSymbolOverride: string,
    clearPastTrades?: boolean
  ) => Promise<void>
  onSubmitTradesJson: (params: {
    rawText: string
    symbolOverride: string
    exchangeOverride: string
    dateOverride: string
    lotSizeOverride: number
    clearPastTrades?: boolean
  }) => Promise<void>
  onSyncOpenAlgoToday: () => Promise<TodayTradeGroup[]>
  onImportTodayGroups: (groups: TodayTradeGroup[]) => Promise<void>
  onDownloadHistorifyRange: (params: {
    symbol: string
    exchange: string
    startDateISO: string
    endDateISO: string
    forceRefresh?: boolean
  }) => Promise<void>
  onJumpToSession: (symbol: string, dateISO: string) => void
  onClearSessionTrades: (id: string) => Promise<void>
  onClearAllTrades: () => Promise<void>
  onDeleteSession: (id: string) => Promise<void>
  onExportBackup: () => void
  onLoadDemo: () => Promise<void>
  onWipeVault: () => Promise<void>
  onNotify: (msg: string, type?: 'ok' | 'err') => void
}

const SCREENSHOT_TRADES_SPEC = [
  'Extract my trades from these screenshots into a Trades-Only JSON for Trading Homework:',
  '',
  '{',
  '  "symbol": "NIFTY",',
  '  "exchange": "NSE_INDEX",',
  '  "date": "YYYY-MM-DD",',
  '  "lotSize": 65,',
  '  "orders": [',
  '    [1, "09:24", "09:24 AM", "BUY", "Limit", "25850 CE", 130, 2, 182.50, "LE", "EXECUTED"],',
  '    [2, "09:36", "09:36 AM", "SELL", "Market", "25850 CE", 130, 2, 203.20, "LX", "EXECUTED"]',
  '  ],',
  '  "psychologyNotes": []',
  '}',
  '',
  'Rules: Option buyers -> BUY CE = LE, SELL CE = LX, BUY PE = SE, SELL PE = SX.',
  'Cancelled or rejected orders must use status "CANCELLED" or "REJECTED".',
  'Return ONLY valid JSON (no candles needed — OpenAlgo will auto-fetch 1m candles via Historify).',
].join('\n')

export function HomeworkVaultModal({
  open,
  initialTab = 'files',
  allSessions,
  symbolOptions,
  activeSymbol,
  activeDateISO,
  onClose,
  onImportFiles,
  onSubmitTradesJson,
  onSyncOpenAlgoToday,
  onImportTodayGroups,
  onDownloadHistorifyRange,
  onJumpToSession,
  onClearSessionTrades,
  onClearAllTrades,
  onDeleteSession,
  onExportBackup,
  onLoadDemo,
  onWipeVault,
  onNotify,
}: VaultModalProps) {
  const [modalTab, setModalTab] = useState<'files' | 'tradesJson' | 'sync' | 'historify'>(initialTab)
  const [csvSymbol, setCsvSymbol] = useState('')
  const [dragOver, setDragOver] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  // Trades JSON paste form
  const [tradesJsonText, setTradesJsonText] = useState('')
  const [tjSymbol, setTjSymbol] = useState(activeSymbol && !activeSymbol.includes('DEMO') ? activeSymbol : 'NIFTY')
  const [tjExchange, setTjExchange] = useState('NSE_INDEX')
  const [tjDate, setTjDate] = useState(activeDateISO || parseDateToISO())
  const [tjLotSize, setTjLotSize] = useState(65)
  const [clearPastTrades, setClearPastTrades] = useState(false)
  const [submittingTj, setSubmittingTj] = useState(false)

  // Historify manual download form (defaults to today's date for both From and To)
  const [histSymbol, setHistSymbol] = useState(activeSymbol && !activeSymbol.includes('DEMO') ? activeSymbol : 'NIFTY')
  const [histExchange, setHistExchange] = useState('NSE_INDEX')
  const [histFromDate, setHistFromDate] = useState(() => parseDateToISO())
  const [histToDate, setHistToDate] = useState(() => parseDateToISO())
  const [downloadingHist, setDownloadingHist] = useState(false)

  // OpenAlgo Today Sync
  const [syncingToday, setSyncingToday] = useState(false)
  const [todayGroups, setTodayGroups] = useState<TodayTradeGroup[] | null>(null)
  const [importingGroups, setImportingGroups] = useState(false)

  useEffect(() => {
    if (open) {
      setModalTab(initialTab)
      const today = parseDateToISO()
      setHistFromDate(today)
      setHistToDate(today)
      if (activeSymbol && !activeSymbol.includes('DEMO')) {
        setHistSymbol(activeSymbol)
      }
    }
  }, [open, initialTab, activeSymbol])

  if (!open) return null

  const sortedSessions = allSessions
    .slice()
    .sort((a, b) => a.symbol.localeCompare(b.symbol) || b.dateISO.localeCompare(a.dateISO))
  const sessionsWithTrades = sortedSessions.filter((s) => (s.orders || []).length > 0)

  const handleCopySpec = async (spec: string) => {
    try {
      await navigator.clipboard.writeText(spec)
      onNotify('Copied format spec to clipboard', 'ok')
    } catch {
      onNotify('Could not access clipboard', 'err')
    }
  }

  const handleFetchToday = async () => {
    setSyncingToday(true)
    try {
      const groups = await onSyncOpenAlgoToday()
      setTodayGroups(groups)
    } finally {
      setSyncingToday(false)
    }
  }

  return (
    <div
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      className="fixed inset-0 z-60 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
    >
      <div className="w-full max-w-[640px] max-h-[90vh] bg-[#0a0a0a] border border-[#3a3a3a] rounded-xl flex flex-col overflow-hidden shadow-2xl">
        <div className="flex items-center justify-between px-4 py-3 border-b border-[#262626] bg-[#121212]">
          <h3 className="text-[13.5px] font-semibold text-white">
            Data Vault, OpenAlgo Sync &amp; Importer
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="px-2 py-1 rounded bg-[#191919] border border-[#262626] text-neutral-300 hover:text-white cursor-pointer"
          >
            ✕
          </button>
        </div>

        {/* Sub-navigation inside Vault modal */}
        <div className="grid grid-cols-4 bg-[#121212] border-b border-[#262626] text-[11.5px]">
          {(
            [
              { id: 'files', label: 'Files / Vault' },
              { id: 'tradesJson', label: 'Paste Trades JSON' },
              { id: 'sync', label: 'OpenAlgo Today' },
              { id: 'historify', label: 'Historify 1m' },
            ] as const
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setModalTab(t.id)}
              className={`py-2 px-2 border-b-2 cursor-pointer transition-colors ${
                modalTab === t.id
                  ? 'border-white text-white font-semibold bg-[#191919]'
                  : 'border-transparent text-neutral-400 hover:text-neutral-200'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3.5 text-xs">
          {/* TAB A: DROP FILES + STORED SESSIONS */}
          {modalTab === 'files' && (
            <>
              <div
                onClick={() => fileInputRef.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault()
                  setDragOver(true)
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setDragOver(false)
                  if (e.dataTransfer.files?.length) {
                    void onImportFiles(e.dataTransfer.files, csvSymbol, clearPastTrades)
                  }
                }}
                className={`border-[1.5px] border-dashed rounded-xl p-4 text-center cursor-pointer transition-colors ${
                  dragOver
                    ? 'border-white bg-[#121212]'
                    : 'border-[#3a3a3a] bg-black hover:border-white hover:bg-[#121212]'
                }`}
              >
                <div className="text-white font-semibold text-[13px] mb-1">
                  Drop files here or click to browse
                </div>
                <div className="text-neutral-400 text-[11px] leading-relaxed">
                  Daily Session <b>.json</b> • Trades-Only <b>.json</b> • Legacy <b>.html</b> •
                  Raw 1m OHLC <b>.csv / .json</b> • Master Backup <b>.json</b>
                </div>
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".json,.html,.htm,.csv,.txt"
                  className="hidden"
                  onChange={(e) => {
                    if (e.target.files?.length) {
                      void onImportFiles(e.target.files, csvSymbol, clearPastTrades)
                    }
                    e.target.value = ''
                  }}
                />
              </div>

              <div className="border border-[#1c1c1c] rounded-lg px-3 py-2 bg-[#121212] flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-neutral-400">
                    Symbol label for raw CSV/OHLC or array JSON imports:
                  </span>
                  <input
                    type="text"
                    value={csvSymbol}
                    onChange={(e) => setCsvSymbol(e.target.value)}
                    placeholder="e.g. NIFTY"
                    className="w-36 bg-black border border-[#262626] rounded px-2 py-1 text-white font-mono text-[11px] outline-none"
                  />
                </div>
                <label className="flex items-center gap-2 cursor-pointer text-[11px] text-neutral-300 pt-1 border-t border-[#1c1c1c]">
                  <input
                    type="checkbox"
                    checked={clearPastTrades}
                    onChange={(e) => setClearPastTrades(e.target.checked)}
                  />
                  <span>
                    Clear all past trades before ingesting Trades JSON (keeps stored 1m candles)
                  </span>
                </label>
              </div>

              <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212]">
                <div className="text-[10.5px] uppercase tracking-wider text-neutral-500 font-semibold mb-2 flex items-center justify-between gap-2">
                  <span>Stored Continuous History (IndexedDB + SQLite)</span>
                  <div className="flex items-center gap-2">
                    {sessionsWithTrades.length > 0 && (
                      <button
                        type="button"
                        onClick={() => void onClearAllTrades()}
                        className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300 hover:bg-amber-500/20 hover:text-white text-[10px] normal-case font-medium cursor-pointer"
                      >
                        Clear All Trades
                      </button>
                    )}
                    <span className="font-mono text-neutral-300">
                      {sortedSessions.length} stored day{sortedSessions.length === 1 ? '' : 's'}
                    </span>
                  </div>
                </div>
                <div className="max-h-[220px] overflow-y-auto flex flex-col gap-1">
                  {!sortedSessions.length ? (
                    <div className="py-4 text-center text-neutral-500 text-[11px]">
                      Vault is empty. Drop files above, paste screenshot Trades JSON, or sync
                      today&apos;s trades from OpenAlgo.
                    </div>
                  ) : (
                    sortedSessions.map((s) => {
                      const execN = (s.orders || []).filter(
                        (o) => String(o[10] || 'EXECUTED').toUpperCase() === 'EXECUTED'
                      ).length
                      const cancN = (s.orders || []).length - execN
                      return (
                        <div
                          key={s.id}
                          className="flex items-center justify-between gap-2 px-2 py-1.5 bg-[#0a0a0a] border border-[#1c1c1c] rounded-md"
                        >
                          <div className="min-w-0">
                            <div className="font-semibold text-white text-[11.5px]">
                              {s.symbol} •{' '}
                              <span className="font-mono">
                                {s.dateLabel || formatDateLabel(s.dateISO)}
                              </span>
                            </div>
                            <div className="font-mono text-[10px] text-neutral-500">
                              {(s.candles || []).length} bars
                              {s.hasRawCandles ? ' (raw)' : ''} • {execN} exec
                              {cancN ? `, ${cancN} canc` : ''} •{' '}
                              {(s.psychologyNotes || []).length} notes
                            </div>
                          </div>
                          <div className="flex gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                onClose()
                                onJumpToSession(s.symbol, s.dateISO)
                              }}
                              className="px-2 py-0.5 rounded bg-[#191919] border border-[#262626] text-neutral-200 hover:bg-[#242424] text-[10.5px] cursor-pointer"
                            >
                              Open
                            </button>
                            {(s.orders || []).length > 0 && (
                              <button
                                type="button"
                                title="Remove only trades for this day (keeps 1m candles)"
                                onClick={() => void onClearSessionTrades(s.id)}
                                className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300 hover:bg-amber-500/20 hover:text-white text-[10.5px] cursor-pointer"
                              >
                                Clear Trades
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => void onDeleteSession(s.id)}
                              className="px-2 py-0.5 rounded bg-red-500/12 border border-red-500/35 text-red-300 hover:bg-red-500/25 hover:text-white text-[10.5px] cursor-pointer"
                            >
                              Del
                            </button>
                          </div>
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            </>
          )}

          {/* TAB B: PASTE TRADES-ONLY JSON (FROM SCREENSHOTS) */}
          {modalTab === 'tradesJson' && (
            <div className="flex flex-col gap-3">
              <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212] flex flex-col gap-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <div className="text-white font-semibold text-xs">
                      Paste Screenshot-Generated Trades JSON
                    </div>
                    <div className="text-neutral-400 text-[11px]">
                      Submit just your day&apos;s trades — OpenAlgo checks IndexedDB and
                      auto-downloads 1m candles via Historify if missing.
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleCopySpec(SCREENSHOT_TRADES_SPEC)}
                    className="px-2.5 py-1 rounded bg-[#191919] border border-[#3a3a3a] text-neutral-200 hover:text-white text-[11px] shrink-0 cursor-pointer"
                  >
                    Copy AI Prompt
                  </button>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  <div>
                    <label className="block text-[10px] text-neutral-500 mb-1">
                      Fallback Symbol
                    </label>
                    <input
                      list="hw-symbol-datalist"
                      value={tjSymbol}
                      onChange={(e) => setTjSymbol(e.target.value)}
                      placeholder="NIFTY"
                      className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-white font-mono text-[11px]"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] text-neutral-500 mb-1">Exchange</label>
                    <select
                      value={tjExchange}
                      onChange={(e) => setTjExchange(e.target.value)}
                      className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-white font-mono text-[11px]"
                    >
                      <option value="NSE_INDEX">NSE_INDEX</option>
                      <option value="BSE_INDEX">BSE_INDEX</option>
                      <option value="NSE">NSE</option>
                      <option value="BSE">BSE</option>
                      <option value="NFO">NFO</option>
                      <option value="BFO">BFO</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[10px] text-neutral-500 mb-1">
                      Fallback Date
                    </label>
                    <input
                      type="date"
                      value={tjDate}
                      onChange={(e) => setTjDate(e.target.value)}
                      className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-white font-mono text-[11px]"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] text-neutral-500 mb-1">Lot Size</label>
                    <input
                      type="number"
                      min={1}
                      value={tjLotSize}
                      onChange={(e) => setTjLotSize(Math.max(1, Number(e.target.value) || 1))}
                      className="w-full bg-black border border-[#262626] rounded px-2 py-1 text-white font-mono text-[11px]"
                    />
                  </div>
                </div>

                <textarea
                  rows={9}
                  value={tradesJsonText}
                  onChange={(e) => setTradesJsonText(e.target.value)}
                  placeholder='Paste JSON here — e.g. {"symbol":"NIFTY","date":"2026-11-28","orders":[[1,"09:24","09:24 AM","BUY","Limit","25850 CE",130,2,182.5,"LE","EXECUTED"]]} or a raw array of orders'
                  className="w-full bg-black border border-[#262626] rounded-md p-2.5 text-neutral-200 font-mono text-[11px] outline-none focus:border-[#444] resize-y"
                />

                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <label className="flex items-center gap-2 cursor-pointer text-[11px] text-neutral-300">
                    <input
                      type="checkbox"
                      checked={clearPastTrades}
                      onChange={(e) => setClearPastTrades(e.target.checked)}
                    />
                    <span>Clear past trades before ingesting (keeps 1m candles)</span>
                  </label>
                  <button
                    type="button"
                    disabled={submittingTj || !tradesJsonText.trim()}
                    onClick={async () => {
                      setSubmittingTj(true)
                      try {
                        await onSubmitTradesJson({
                          rawText: tradesJsonText,
                          symbolOverride: tjSymbol,
                          exchangeOverride: tjExchange,
                          dateOverride: tjDate,
                          lotSizeOverride: tjLotSize,
                          clearPastTrades,
                        })
                        setTradesJsonText('')
                      } finally {
                        setSubmittingTj(false)
                      }
                    }}
                    className="px-3.5 py-1.5 rounded bg-white text-black font-semibold text-xs hover:bg-neutral-200 disabled:opacity-45 cursor-pointer"
                  >
                    {submittingTj
                      ? 'Ingesting & Checking Candles...'
                      : 'Ingest Trades & Auto-Fetch Candles'}
                  </button>
                </div>
              </div>

              {/* Stored Day-by-Day Trades List */}
              <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212]">
                <div className="text-[10.5px] uppercase tracking-wider text-neutral-500 font-semibold mb-2 flex items-center justify-between gap-2">
                  <span>Stored Day Trades JSON History (Day-by-Day)</span>
                  <div className="flex items-center gap-2">
                    {sessionsWithTrades.length > 0 && (
                      <button
                        type="button"
                        onClick={() => void onClearAllTrades()}
                        className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300 hover:bg-amber-500/20 hover:text-white text-[10px] normal-case font-medium cursor-pointer"
                      >
                        Clear All Trades
                      </button>
                    )}
                    <span className="font-mono text-neutral-300">
                      {sessionsWithTrades.length} day{sessionsWithTrades.length === 1 ? '' : 's'}
                    </span>
                  </div>
                </div>
                <div className="max-h-[180px] overflow-y-auto flex flex-col gap-1">
                  {!sessionsWithTrades.length ? (
                    <div className="py-3 text-center text-neutral-500 text-[11px]">
                      No trades stored yet. Paste or drop Trades JSON above.
                    </div>
                  ) : (
                    sessionsWithTrades.map((s) => {
                      const execN = (s.orders || []).filter(
                        (o) => String(o[10] || 'EXECUTED').toUpperCase() === 'EXECUTED'
                      ).length
                      const cancN = (s.orders || []).length - execN
                      return (
                        <div
                          key={s.id}
                          className="flex items-center justify-between gap-2 px-2 py-1.5 bg-[#0a0a0a] border border-[#1c1c1c] rounded-md"
                        >
                          <div className="min-w-0">
                            <div className="font-semibold text-white text-[11.5px]">
                              {s.symbol} •{' '}
                              <span className="font-mono">
                                {s.dateLabel || formatDateLabel(s.dateISO)}
                              </span>
                            </div>
                            <div className="font-mono text-[10px] text-neutral-500">
                              {s.orders.length} orders ({execN} exec
                              {cancN ? `, ${cancN} canc` : ''}) • {(s.candles || []).length} bars
                            </div>
                          </div>
                          <div className="flex gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                onClose()
                                onJumpToSession(s.symbol, s.dateISO)
                              }}
                              className="px-2 py-0.5 rounded bg-[#191919] border border-[#262626] text-neutral-200 hover:bg-[#242424] text-[10.5px] cursor-pointer"
                            >
                              Open
                            </button>
                            <button
                              type="button"
                              title="Remove only trades for this day (keeps stored 1m candles)"
                              onClick={() => void onClearSessionTrades(s.id)}
                              className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300 hover:bg-amber-500/20 hover:text-white text-[10.5px] cursor-pointer"
                            >
                              Clear Trades
                            </button>
                            <button
                              type="button"
                              onClick={() => void onDeleteSession(s.id)}
                              className="px-2 py-0.5 rounded bg-red-500/12 border border-red-500/35 text-red-300 hover:bg-red-500/25 hover:text-white text-[10.5px] cursor-pointer"
                            >
                              Del
                            </button>
                          </div>
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            </div>
          )}

          {/* TAB C: SYNC TODAY FROM OPENALGO ORDERBOOK / TRADEBOOK */}
          {modalTab === 'sync' && (
            <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212] flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-white font-semibold text-xs">
                    Import Today&apos;s Trades from OpenAlgo
                  </div>
                  <div className="text-neutral-400 text-[11px]">
                    Pulls today&apos;s Orderbook + Tradebook from your active broker (or Sandbox in
                    Analyze mode), groups options by underlying, and auto-downloads 1m candles via
                    Historify.
                  </div>
                </div>
                <button
                  type="button"
                  disabled={syncingToday}
                  onClick={() => void handleFetchToday()}
                  className="px-3 py-1.5 rounded bg-white text-black font-semibold text-xs hover:bg-neutral-200 disabled:opacity-50 shrink-0 cursor-pointer"
                >
                  {syncingToday ? 'Fetching...' : 'Fetch Today Orders'}
                </button>
              </div>

              {todayGroups && (
                <div className="flex flex-col gap-2">
                  {todayGroups.length === 0 ? (
                    <div className="p-4 text-center text-neutral-500 bg-black border border-[#1c1c1c] rounded-md text-[11px]">
                      No orders found in today&apos;s orderbook.
                    </div>
                  ) : (
                    <>
                      {todayGroups.map((g) => (
                        <div
                          key={`${g.symbol}::${g.dateISO}`}
                          className="flex items-center justify-between p-2.5 bg-black border border-[#262626] rounded-md"
                        >
                          <div>
                            <div className="font-semibold text-white font-mono">
                              {g.symbol} ({g.exchange}) • {g.dateISO}
                            </div>
                            <div className="text-[11px] text-neutral-400 font-mono">
                              {g.execCount} executed, {g.cancCount} cancelled/other • Lot size{' '}
                              {g.lotSize}
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={importingGroups}
                            onClick={async () => {
                              setImportingGroups(true)
                              try {
                                await onImportTodayGroups([g])
                                onClose()
                              } finally {
                                setImportingGroups(false)
                              }
                            }}
                            className="px-2.5 py-1 rounded bg-white text-black font-semibold text-[11px] hover:bg-neutral-200 cursor-pointer"
                          >
                            {importingGroups ? 'Syncing...' : 'Import & Open'}
                          </button>
                        </div>
                      ))}
                      {todayGroups.length > 1 && (
                        <button
                          type="button"
                          disabled={importingGroups}
                          onClick={async () => {
                            setImportingGroups(true)
                            try {
                              await onImportTodayGroups(todayGroups)
                              onClose()
                            } finally {
                              setImportingGroups(false)
                            }
                          }}
                          className="w-full py-1.5 rounded bg-white text-black font-semibold text-xs hover:bg-neutral-200 cursor-pointer"
                        >
                          Import All ({todayGroups.length} Symbols)
                        </button>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          )}

          {/* TAB D: HISTORIFY 1M DOWNLOADER */}
          {modalTab === 'historify' && (
            <div className="border border-[#1c1c1c] rounded-lg p-3 bg-[#121212] flex flex-col gap-3">
              <div className="flex items-start justify-between gap-2 flex-wrap">
                <div>
                  <div className="text-white font-semibold text-xs">
                    Download 1-Minute Candles via Historify
                  </div>
                  <div className="text-neutral-400 text-[11px]">
                    Fetches 1m OHLC for a single date or date range from your connected broker into
                    Historify DuckDB and caches each trading day in IndexedDB (preserving existing
                    trades and notes).
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {[
                    { label: 'Today', daysBack: 0 },
                    { label: '5D', daysBack: 4 },
                    { label: '15D', daysBack: 14 },
                    { label: '30D', daysBack: 29 },
                  ].map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => {
                        const end = new Date()
                        const start = new Date(
                          end.getFullYear(),
                          end.getMonth(),
                          end.getDate() - preset.daysBack
                        )
                        const fromStr = `${start.getFullYear()}-${String(start.getMonth() + 1).padStart(2, '0')}-${String(start.getDate()).padStart(2, '0')}`
                        setHistFromDate(fromStr)
                        setHistToDate(parseDateToISO())
                      }}
                      className="px-2 py-0.5 rounded bg-[#191919] border border-[#262626] text-[10.5px] text-neutral-300 hover:text-white hover:border-[#404040] cursor-pointer"
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                <div>
                  <label className="block text-[10px] text-neutral-500 mb-1">Symbol</label>
                  <input
                    list="hw-symbol-datalist"
                    value={histSymbol}
                    onChange={(e) => setHistSymbol(e.target.value)}
                    placeholder="NIFTY"
                    className="w-full bg-black border border-[#262626] rounded px-2 py-1.5 text-white font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-neutral-500 mb-1">Exchange</label>
                  <select
                    value={histExchange}
                    onChange={(e) => setHistExchange(e.target.value)}
                    className="w-full bg-black border border-[#262626] rounded px-2 py-1.5 text-white font-mono text-xs"
                  >
                    <option value="NSE_INDEX">NSE_INDEX</option>
                    <option value="BSE_INDEX">BSE_INDEX</option>
                    <option value="NSE">NSE</option>
                    <option value="BSE">BSE</option>
                    <option value="NFO">NFO</option>
                    <option value="BFO">BFO</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] text-neutral-500 mb-1">From Date</label>
                  <input
                    type="date"
                    value={histFromDate}
                    max={parseDateToISO()}
                    onChange={(e) => {
                      const nextFrom = e.target.value
                      setHistFromDate(nextFrom)
                      if (nextFrom && histToDate && nextFrom > histToDate) {
                        setHistToDate(nextFrom)
                      }
                    }}
                    className="w-full bg-black border border-[#262626] rounded px-2 py-1.5 text-white font-mono text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-neutral-500 mb-1">To Date</label>
                  <input
                    type="date"
                    value={histToDate}
                    min={histFromDate || undefined}
                    max={parseDateToISO()}
                    onChange={(e) => {
                      const nextTo = e.target.value
                      setHistToDate(nextTo)
                      if (nextTo && histFromDate && nextTo < histFromDate) {
                        setHistFromDate(nextTo)
                      }
                    }}
                    className="w-full bg-black border border-[#262626] rounded px-2 py-1.5 text-white font-mono text-xs"
                  />
                </div>
              </div>
              {histFromDate && histToDate && histFromDate > histToDate && (
                <div className="text-[11px] text-red-400">
                  From Date must be on or before To Date.
                </div>
              )}
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-[11px] text-neutral-500 font-mono">
                  {histFromDate && histToDate
                    ? histFromDate === histToDate
                      ? `Single day: ${histFromDate}`
                      : `Range: ${histFromDate} → ${histToDate}`
                    : 'Select From and To dates'}
                </span>
                <button
                  type="button"
                  disabled={
                    downloadingHist ||
                    !histSymbol.trim() ||
                    !histFromDate ||
                    !histToDate ||
                    histFromDate > histToDate
                  }
                  onClick={async () => {
                    setDownloadingHist(true)
                    try {
                      await onDownloadHistorifyRange({
                        symbol: histSymbol.trim(),
                        exchange: histExchange,
                        startDateISO: histFromDate,
                        endDateISO: histToDate,
                        forceRefresh: true,
                      })
                    } finally {
                      setDownloadingHist(false)
                    }
                  }}
                  className="px-3.5 py-1.5 rounded bg-white text-black font-semibold text-xs hover:bg-neutral-200 disabled:opacity-50 cursor-pointer"
                >
                  {downloadingHist
                    ? 'Downloading...'
                    : histFromDate === histToDate
                      ? 'Download 1m Candles'
                      : 'Download Date Range'}
                </button>
              </div>
            </div>
          )}

          <datalist id="hw-symbol-datalist">
            {symbolOptions.map((s) => (
              <option key={`${s.symbol}:${s.exchange}`} value={s.symbol}>
                {s.label}
              </option>
            ))}
          </datalist>
        </div>

        <div className="flex items-center justify-between flex-wrap gap-2 px-4 py-2.5 border-t border-[#262626] bg-[#121212]">
          <div className="flex gap-1.5 flex-wrap">
            <button
              type="button"
              onClick={onExportBackup}
              className="px-2.5 py-1.5 rounded bg-[#191919] border border-[#262626] text-neutral-300 hover:text-white text-[11.5px] cursor-pointer"
            >
              Export Backup (.json)
            </button>
            <button
              type="button"
              onClick={() => void onLoadDemo()}
              className="px-2.5 py-1.5 rounded bg-[#191919] border border-[#262626] text-neutral-300 hover:text-white text-[11.5px] cursor-pointer"
            >
              Load 2-Day Demo
            </button>
          </div>
          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={() => void onWipeVault()}
              className="px-2.5 py-1.5 rounded bg-red-500/12 border border-red-500/35 text-red-300 hover:bg-red-500/25 hover:text-white text-[11.5px] cursor-pointer"
            >
              Wipe All
            </button>
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-1.5 rounded bg-white text-black font-semibold text-[11.5px] hover:bg-neutral-200 cursor-pointer"
            >
              Done
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

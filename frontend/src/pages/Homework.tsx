import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type HomeworkSymbolOption, type TodayTradeGroup, homeworkApi } from '@/api/homework'
import {
  HomeworkChartPane,
  type HomeworkChartPaneHandle,
} from '@/components/homework/HomeworkChartPane'
import { HomeworkSidebarSplitter } from '@/components/homework/HomeworkSidebarSplitter'
import {
  HomeworkSettingsModal,
  HomeworkVaultModal,
} from '@/components/homework/HomeworkModals'
import { HomeworkSidebar } from '@/components/homework/HomeworkSidebar'
import { Navbar } from '@/components/layout/Navbar'
import { intervalToMinutes } from '@/lib/homework/homeworkFeed'
import {
  buildContinuousTimeline,
  canonicalHomeworkSymbol,
  createDemoSessions,
  extractSessionFromHtml,
  formatDateLabel,
  inferExchangeForSymbol,
  ingestRawMinuteImport,
  ingestSessionPayload,
  mergeHomeworkSessionRecords,
  type NormalizedTradesSession,
  normalizeTradesOnlyBatch,
  parseDateToISO,
  parseRawMinuteData,
} from '@/lib/homework/parser'
import {
  dbClear,
  dbDelete,
  dbGet,
  dbGetAll,
  dbPut,
  getDefaultPrefs,
  loadPrefs,
  savePrefs,
} from '@/lib/homework/storage'
import type {
  HomeworkCandleTuple,
  HomeworkOrderTuple,
  HomeworkPrefs,
  HomeworkSessionRecord,
  MappedPsyNote,
  PanelScope,
  PsychologyNoteInput,
  SidebarTab,
} from '@/lib/homework/types'
import { showToast } from '@/utils/toast'

const TF_MIN_TO_CODE: Record<number, string> = {
  1: '1m',
  2: '2m',
  3: '3m',
  5: '5m',
  10: '10m',
  15: '15m',
  30: '30m',
  60: '1h',
}

export default function Homework() {
  const [prefs, setPrefs] = useState<HomeworkPrefs>(() => loadPrefs())
  const [allSessions, setAllSessions] = useState<HomeworkSessionRecord[]>([])
  const [symbolOptions, setSymbolOptions] = useState<HomeworkSymbolOption[]>([])
  const [activeSymbol, setActiveSymbol] = useState('')
  const [activeDateISO, setActiveDateISO] = useState('')
  const [interval, setIntervalState] = useState<string>(() => {
    const p = loadPrefs()
    return p.chartInterval || TF_MIN_TO_CODE[p.timeframe] || '1m'
  })
  const [chartType, setChartType] = useState<string>(() => loadPrefs().chartType || 'candlestick')
  const [feedRevision, setFeedRevision] = useState(0)

  const [scope, setScope] = useState<PanelScope>('day')
  const [activeTab, setActiveTab] = useState<SidebarTab>('orders')
  const [selectedOrderUid, setSelectedOrderUid] = useState<number | null>(null)
  const [selectedRTId, setSelectedRTId] = useState<number | null>(null)
  const [selectedPsyUid, setSelectedPsyUid] = useState<string | null>(null)
  const [selectionBannerText, setSelectionBannerText] = useState<string | null>(null)

  const [settingsOpen, setSettingsOpen] = useState(false)
  const [vaultOpen, setVaultOpen] = useState(false)
  const [vaultInitialTab, setVaultInitialTab] = useState<
    'files' | 'tradesJson' | 'sync' | 'historify'
  >('files')
  const [dragOverlay, setDragOverlay] = useState(false)
  const [isAutoDownloading, setIsAutoDownloading] = useState(false)
  const [syncingToday, setSyncingToday] = useState(false)
  const [isMobile, setIsMobile] = useState(() => window.innerWidth <= 820)

  // Trade Replay state
  const [replayPlaying, setReplayPlaying] = useState(false)
  const [replayIdx, setReplayIdx] = useState(-1)
  const [replaySpeed, setReplaySpeed] = useState<1 | 2>(1)
  const replayTimerRef = useRef<number | null>(null)

  // Visible bar range for 'visible' panel scope
  const [visibleRange, setVisibleRange] = useState<{ start: number; end: number } | null>(null)
  const chartRef = useRef<HomeworkChartPaneHandle | null>(null)
  const autoAttemptedRef = useRef<Set<string>>(new Set())
  const dragCounterRef = useRef(0)

  const notify = useCallback((msg: string, type: 'ok' | 'err' = 'ok') => {
    if (type === 'err') showToast.error(msg)
    else showToast.success(msg)
  }, [])

  const updatePrefs = useCallback(
    (updater: (prev: HomeworkPrefs) => HomeworkPrefs) => {
      setPrefs((prev) => {
        const next = updater(prev)
        savePrefs(next)
        return next
      })
    },
    []
  )

  const symbols = useMemo(() => {
    const set = new Set(allSessions.map((s) => s.symbol))
    return Array.from(set).sort()
  }, [allSessions])

  const activeExchange = useMemo(() => {
    const sess = allSessions.find((s) => s.symbol === activeSymbol)
    return sess?.exchange || inferExchangeForSymbol(activeSymbol)
  }, [allSessions, activeSymbol])

  const timeline = useMemo(
    () => buildContinuousTimeline(allSessions, activeSymbol, prefs),
    [allSessions, activeSymbol, prefs]
  )

  // Scoped data for Sidebar & Header KPIs
  const scoped = useMemo(() => {
    if (scope === 'all') {
      return {
        orders: timeline.orders,
        rts: timeline.roundTrips,
        psy: timeline.psyNotes,
      }
    }
    if (scope === 'visible' && visibleRange) {
      return {
        orders: timeline.orders.filter(
          (o) => o.barIdx >= visibleRange.start && o.barIdx <= visibleRange.end
        ),
        rts: timeline.roundTrips.filter(
          (r) => r.endIdx >= visibleRange.start && r.startIdx <= visibleRange.end
        ),
        psy: timeline.psyNotes.filter(
          (p) => p.endIdx >= visibleRange.start && p.startIdx <= visibleRange.end
        ),
      }
    }
    return {
      orders: timeline.orders.filter((o) => o.dateISO === activeDateISO),
      rts: timeline.roundTrips.filter((r) => r.dateISO === activeDateISO),
      psy: timeline.psyNotes.filter((p) => p.dateISO === activeDateISO),
    }
  }, [scope, timeline, visibleRange, activeDateISO])

  const scopedStats = useMemo(() => {
    const exec = scoped.orders.filter((o) => !o.cancelled)
    const canc = scoped.orders.filter((o) => o.cancelled)
    const lots = exec.reduce((s, o) => s + (o.lots || 0), 0)
    const wins = scoped.rts.filter((r) => r.pnl > 0).length
    const losses = scoped.rts.filter((r) => r.pnl <= 0).length
    const gross = scoped.rts.reduce((s, r) => s + r.pnl, 0)
    return {
      execCount: exec.length,
      cancCount: canc.length,
      lots,
      rtCount: scoped.rts.length,
      wins,
      losses,
      grossPnl: gross,
    }
  }, [scoped])

  const activeDaySession = useMemo(
    () =>
      allSessions.find(
        (s) => s.symbol === activeSymbol && s.dateISO === activeDateISO
      ) ?? null,
    [allSessions, activeSymbol, activeDateISO]
  )

  const missingCandlesForActiveDay = Boolean(
    activeDaySession && (!activeDaySession.candles || activeDaySession.candles.length === 0)
  )

  // Reload IndexedDB vault and pick symbol/date
  const reloadVault = useCallback(
    async (preferSymbol?: string | null, preferDateISO?: string | null) => {
      const sessions = await dbGetAll()
      setAllSessions(sessions)
      setFeedRevision((r) => r + 1)

      const symSet = new Set(sessions.map((s) => s.symbol))
      const sortedSyms = Array.from(symSet).sort()
      if (!sortedSyms.length) {
        setActiveSymbol('')
        setActiveDateISO('')
        return
      }

      let targetSym = sortedSyms[0]
      if (preferSymbol && symSet.has(preferSymbol)) targetSym = preferSymbol
      else if (activeSymbol && symSet.has(activeSymbol)) targetSym = activeSymbol
      else if (prefs.lastSymbol && symSet.has(prefs.lastSymbol)) targetSym = prefs.lastSymbol

      setActiveSymbol(targetSym)
      updatePrefs((p) => ({ ...p, lastSymbol: targetSym }))

      const symDates = sessions
        .filter((s) => s.symbol === targetSym)
        .map((s) => s.dateISO)
        .sort()
      const targetDate =
        preferDateISO && symDates.includes(preferDateISO)
          ? preferDateISO
          : activeDateISO && symDates.includes(activeDateISO)
            ? activeDateISO
            : symDates[symDates.length - 1] || ''
      setActiveDateISO(targetDate)
      if (targetDate) {
        window.setTimeout(() => chartRef.current?.jumpToDate(targetDate), 150)
      }
    },
    [activeDateISO, activeSymbol, prefs.lastSymbol, updatePrefs]
  )

  // Bootstrap: canonicalize alias symbols in IndexedDB, hydrate metadata from db/homework.db & symbol catalog
  useEffect(() => {
    let cancelled = false
    const boot = async () => {
      let localSessions = await dbGetAll()

      // Merge any alias records in IndexedDB (e.g. 'NIFTY 50' / 'Nifty' -> 'NIFTY')
      // so 1m candles cached in the browser stay unified under OpenAlgo's canonical symbol.
      const buckets = new Map<string, HomeworkSessionRecord[]>()
      for (const s of localSessions) {
        const canon = canonicalHomeworkSymbol(s.symbol) || s.symbol
        const key = `${canon}::${s.dateISO}`
        const arr = buckets.get(key) || []
        arr.push(s)
        buckets.set(key, arr)
      }

      const migratedUpserts: HomeworkSessionRecord[] = []
      const migratedDeletes: string[] = []
      for (const [targetId, bucket] of buckets.entries()) {
        const canonSym = canonicalHomeworkSymbol(bucket[0].symbol) || bucket[0].symbol
        const needsMerge =
          bucket.length > 1 || bucket.some((s) => s.id !== targetId || s.symbol !== canonSym)
        if (!needsMerge) continue

        // Prefer merging into any pre-existing canonical record first
        const ordered = bucket.slice().sort((a, b) => Number(a.id === targetId) - Number(b.id === targetId))
        let mergedRec: HomeworkSessionRecord | undefined
        for (const item of ordered) {
          mergedRec = mergeHomeworkSessionRecords(mergedRec, item, canonSym)
        }
        if (mergedRec) {
          await dbPut(mergedRec)
          migratedUpserts.push(mergedRec)
          for (const item of bucket) {
            if (item.id !== targetId) {
              await dbDelete(item.id)
              migratedDeletes.push(item.id)
            }
          }
        }
      }

      if (migratedUpserts.length || migratedDeletes.length) {
        localSessions = await dbGetAll()
        if (prefs.lastSymbol && canonicalHomeworkSymbol(prefs.lastSymbol) !== prefs.lastSymbol) {
          updatePrefs((p) => ({ ...p, lastSymbol: canonicalHomeworkSymbol(p.lastSymbol) }))
        }
        if (migratedUpserts.length) {
          void homeworkApi.bulkSaveSessions(migratedUpserts).catch(() => {})
        }
        for (const delId of migratedDeletes) {
          void homeworkApi.deleteSession(delId).catch(() => {})
        }
        if (!cancelled) {
          notify(`Merged ${migratedDeletes.length || migratedUpserts.length} Nifty 50 / alias day(s) into NIFTY`, 'ok')
        }
      }

      try {
        const [serverSessions, syms] = await Promise.all([
          homeworkApi.listSessions(),
          homeworkApi.listSymbols(),
        ])
        if (cancelled) return
        setSymbolOptions(syms)

        if (serverSessions && serverSessions.length) {
          const localMap = new Map(localSessions.map((s) => [s.id, s]))
          let merged = false
          for (const srv of serverSessions) {
            const canonSym = canonicalHomeworkSymbol(srv.symbol) || srv.symbol
            const canonId = `${canonSym}::${srv.dateISO}`
            const loc = localMap.get(canonId) || localMap.get(srv.id)
            if (!loc) {
              await dbPut({
                id: canonId,
                symbol: canonSym,
                exchange: srv.exchange || inferExchangeForSymbol(canonSym),
                dateISO: srv.dateISO,
                dateLabel: srv.dateLabel || formatDateLabel(srv.dateISO),
                currencySymbol: srv.currencySymbol || '₹',
                lotSize: srv.lotSize || 65,
                hasRawCandles: false,
                candles: [],
                orders: (srv.orders || []) as HomeworkOrderTuple[],
                psychologyNotes: (srv.psychologyNotes || []) as PsychologyNoteInput[],
                updatedAt: srv.updatedAt || Date.now(),
              })
              merged = true
            } else if ((srv.updatedAt || 0) > (loc.updatedAt || 0)) {
              const incoming: HomeworkSessionRecord = {
                ...loc,
                id: canonId,
                symbol: canonSym,
                orders: (srv.orders || loc.orders) as HomeworkOrderTuple[],
                psychologyNotes: (srv.psychologyNotes || loc.psychologyNotes) as PsychologyNoteInput[],
                updatedAt: srv.updatedAt || Date.now(),
              }
              await dbPut(mergeHomeworkSessionRecords(loc, incoming, canonSym))
              merged = true
            }
          }
          if (merged) {
            await reloadVault()
            return
          }
        }
      } catch {
        // Offline or unauthenticated fallback: IndexedDB still works standalone
      }
      if (!cancelled) await reloadVault()
    }
    void boot()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Fetch/Auto-download 1m candles via Historify for a date or date range
  const fetchOrAutoDownloadCandles = useCallback(
    async (params: {
      symbol: string
      exchange?: string
      dateISO?: string
      startDateISO?: string
      endDateISO?: string
      forceRefresh?: boolean
    }) => {
      const sym = canonicalHomeworkSymbol(params.symbol) || params.symbol.trim()
      const exch = (params.exchange || inferExchangeForSymbol(sym)).trim().toUpperCase()
      const startISO = parseDateToISO(params.startDateISO || params.dateISO)
      const endISO = parseDateToISO(params.endDateISO || params.dateISO || startISO)
      if (!sym || sym.includes('(DEMO)')) return
      if (startISO > endISO) {
        notify('From Date must be on or before To Date.', 'err')
        return
      }

      setIsAutoDownloading(true)
      try {
        const res = await homeworkApi.getOrDownloadCandles({
          symbol: sym,
          exchange: exch,
          startDate: startISO,
          endDate: endISO,
          autoDownload: true,
          forceRefresh: params.forceRefresh,
        })

        const rawDays: Record<string, HomeworkCandleTuple[]> =
          res.days && Object.keys(res.days).length > 0
            ? res.days
            : res.candles && res.candles.length > 0
              ? { [endISO]: res.candles }
              : {}

        const savedDates = Object.keys(rawDays)
          .filter((d) => Array.isArray(rawDays[d]) && rawDays[d].length > 0)
          .sort()

        if (savedDates.length > 0) {
          const savedRecords: HomeworkSessionRecord[] = []
          let totalBars = 0
          for (const dayISO of savedDates) {
            const bars = rawDays[dayISO]
            totalBars += bars.length
            const id = `${sym}::${dayISO}`
            const existing = await dbGet(id)
            const record: HomeworkSessionRecord = existing
              ? {
                  ...existing,
                  exchange: res.exchange || existing.exchange || exch,
                  candles: bars,
                  hasRawCandles: true,
                  updatedAt: Date.now(),
                }
              : {
                  id,
                  symbol: sym,
                  exchange: res.exchange || exch,
                  dateISO: dayISO,
                  dateLabel: formatDateLabel(dayISO),
                  currencySymbol: '₹',
                  lotSize: 65,
                  hasRawCandles: true,
                  candles: bars,
                  orders: [],
                  psychologyNotes: [],
                  updatedAt: Date.now(),
                }
            await dbPut(record)
            savedRecords.push(record)
          }

          if (savedRecords.length === 1) {
            void homeworkApi.saveSession(savedRecords[0]).catch(() => {})
          } else {
            void homeworkApi.bulkSaveSessions(savedRecords).catch(() => {})
          }

          const targetDate = savedDates[savedDates.length - 1]
          await reloadVault(sym, targetDate)

          const actionVerb = res.source === 'auto_downloaded' ? 'Downloaded' : 'Loaded'
          if (savedDates.length === 1) {
            notify(
              `${actionVerb} ${totalBars.toLocaleString()} 1m bars for ${sym} (${savedDates[0]}) into Historify & IndexedDB`,
              'ok'
            )
          } else {
            notify(
              `${actionVerb} ${totalBars.toLocaleString()} 1m bars across ${savedDates.length} days for ${sym} (${savedDates[0]} → ${targetDate}) into Historify & IndexedDB`,
              'ok'
            )
          }
        } else {
          const spanLabel = startISO === endISO ? startISO : `${startISO} to ${endISO}`
          notify(
            `No 1m candles returned for ${sym} (${spanLabel}). Make sure broker is logged in or market was open.`,
            'err'
          )
        }
      } catch (err) {
        const msg =
          (err as { response?: { data?: { message?: string } }; message?: string })?.response?.data
            ?.message ||
          (err as Error)?.message ||
          'Historify download failed'
        notify(msg, 'err')
      } finally {
        setIsAutoDownloading(false)
      }
    },
    [notify, reloadVault]
  )

  // Auto-signal Historify download when active day is missing candles in IndexedDB
  useEffect(() => {
    if (!prefs.autoDownloadCandles) return
    if (!activeDaySession) return
    if (activeDaySession.symbol.includes('(DEMO)')) return
    if (activeDaySession.candles && activeDaySession.candles.length > 0) return

    const attemptKey = `${activeDaySession.symbol}::${activeDaySession.dateISO}`
    if (autoAttemptedRef.current.has(attemptKey)) return
    autoAttemptedRef.current.add(attemptKey)

    void fetchOrAutoDownloadCandles({
      symbol: activeDaySession.symbol,
      exchange: activeDaySession.exchange,
      dateISO: activeDaySession.dateISO,
    })
  }, [activeDaySession, prefs.autoDownloadCandles, fetchOrAutoDownloadCandles])

  // Clear selection helper
  const stopReplay = useCallback(() => {
    setReplayPlaying(false)
    if (replayTimerRef.current !== null) {
      window.clearInterval(replayTimerRef.current)
      replayTimerRef.current = null
    }
  }, [])

  const clearSelection = useCallback(() => {
    stopReplay()
    setSelectedOrderUid(null)
    setSelectedRTId(null)
    setSelectedPsyUid(null)
    setSelectionBannerText(null)
  }, [stopReplay])

  // Focus handlers
  const focusOrder = useCallback(
    (uid: number, panToBar = true) => {
      const ord = timeline.orders.find((o) => o.uid === uid)
      if (!ord) return
      stopReplay()
      if (ord.cancelled && !prefs.showCancelled) {
        updatePrefs((p) => ({ ...p, showCancelled: true }))
      }
      setSelectedOrderUid(ord.uid)
      setSelectedRTId(null)
      setSelectedPsyUid(null)
      if (ord.dateISO !== activeDateISO) setActiveDateISO(ord.dateISO)
      if (panToBar) chartRef.current?.focusBarAtTime(ord.dateISO, ord.time24, 56)
      const statusTag = ord.cancelled ? ' [CANC]' : ''
      setSelectionBannerText(
        `${ord.shortDate} ${ord.time12} • ${ord.tradeType}${statusTag} • ${ord.contract} • ${ord.lots}L @ ${timeline.curr}${ord.price.toFixed(2)}`
      )
    },
    [activeDateISO, prefs.showCancelled, stopReplay, timeline.curr, timeline.orders, updatePrefs]
  )

  const focusRoundTrip = useCallback(
    (rtId: number) => {
      const rt = timeline.roundTrips.find((r) => r.id === rtId)
      if (!rt) return
      setSelectedRTId(rt.id)
      setSelectedOrderUid(null)
      setSelectedPsyUid(null)
      if (!prefs.showZones) updatePrefs((p) => ({ ...p, showZones: true }))
      if (rt.dateISO !== activeDateISO) setActiveDateISO(rt.dateISO)
      const posInScope = scoped.rts.findIndex((r) => r.id === rt.id)
      if (posInScope >= 0) setReplayIdx(posInScope)
      chartRef.current?.focusTimeWindow(rt.dateISO, rt.startTime24, rt.endTime24, 22)
      setSelectionBannerText(
        `${rt.shortDate} ${rt.startTime24}-${rt.endTime24} • ${rt.contract} • ${rt.pnl >= 0 ? '+' : '-'}${timeline.curr}${Math.abs(rt.pnl).toFixed(2)}`
      )
    },
    [activeDateISO, prefs.showZones, scoped.rts, timeline.curr, timeline.roundTrips, updatePrefs]
  )

  const focusPsyNote = useCallback(
    (note: MappedPsyNote) => {
      stopReplay()
      setSelectedPsyUid(note.uid)
      setSelectedRTId(null)
      setSelectedOrderUid(null)
      if (!prefs.showZones) updatePrefs((p) => ({ ...p, showZones: true }))
      if (note.dateISO !== activeDateISO) setActiveDateISO(note.dateISO)
      chartRef.current?.focusTimeWindow(note.dateISO, note.startTime, note.endTime, 18)
      setSelectionBannerText(`${note.shortDate} ${note.window} • ${note.title}`)
    },
    [activeDateISO, prefs.showZones, stopReplay, updatePrefs]
  )

  // Trade-by-Trade Replay controls
  const stepReplay = useCallback(
    (delta: number) => {
      if (!scoped.rts.length) return
      let next = replayIdx + delta
      if (next < 0) next = scoped.rts.length - 1
      if (next >= scoped.rts.length) next = 0
      setReplayIdx(next)
      focusRoundTrip(scoped.rts[next].id)
    },
    [focusRoundTrip, replayIdx, scoped.rts]
  )

  const toggleReplay = useCallback(() => {
    if (!scoped.rts.length) return
    if (replayPlaying) {
      stopReplay()
      return
    }
    setReplayPlaying(true)
    const startIdx = replayIdx < 0 || replayIdx >= scoped.rts.length - 1 ? 0 : replayIdx + 1
    setReplayIdx(startIdx)
    focusRoundTrip(scoped.rts[startIdx].id)

    let cur = startIdx
    replayTimerRef.current = window.setInterval(
      () => {
        if (cur >= scoped.rts.length - 1) {
          stopReplay()
          return
        }
        cur += 1
        setReplayIdx(cur)
        focusRoundTrip(scoped.rts[cur].id)
      },
      replaySpeed === 2 ? 1250 : 2400
    )
  }, [focusRoundTrip, replayIdx, replayPlaying, replaySpeed, scoped.rts, stopReplay])

  useEffect(() => () => stopReplay(), [stopReplay])

  // Psychology note CRUD
  const handleAddPsyNote = useCallback(
    async (dateISO: string, note: PsychologyNoteInput) => {
      const id = `${activeSymbol}::${dateISO}`
      const existing = await dbGet(id)
      if (!existing) {
        notify('Select or create a session for this date first', 'err')
        return
      }
      const updated: HomeworkSessionRecord = {
        ...existing,
        psychologyNotes: [...(existing.psychologyNotes || []), note],
        updatedAt: Date.now(),
      }
      await dbPut(updated)
      void homeworkApi.saveSession(updated).catch(() => {})
      await reloadVault(activeSymbol, dateISO)
      notify('Psychology note saved', 'ok')
    },
    [activeSymbol, notify, reloadVault]
  )

  const handleDeletePsyNote = useCallback(
    async (sessionId: string, rawId: string) => {
      const existing = await dbGet(sessionId)
      if (!existing) return
      const updated: HomeworkSessionRecord = {
        ...existing,
        psychologyNotes: (existing.psychologyNotes || []).filter(
          (n, idx) => String(n.id || idx) !== rawId
        ),
        updatedAt: Date.now(),
      }
      await dbPut(updated)
      void homeworkApi.saveSession(updated).catch(() => {})
      if (selectedPsyUid?.endsWith(`_${rawId}`)) clearSelection()
      await reloadVault(activeSymbol, activeDateISO)
      notify('Note deleted', 'ok')
    },
    [activeDateISO, activeSymbol, clearSelection, notify, reloadVault, selectedPsyUid]
  )

  // Shared helper to strip orders from all stored sessions (preserving 1m candles & notes)
  const clearAllTradesSilent = useCallback(async (): Promise<number> => {
    const sessions = await dbGetAll()
    const updatedToSync: HomeworkSessionRecord[] = []
    let clearedDays = 0

    for (const s of sessions) {
      if (!s.orders || s.orders.length === 0) continue
      clearedDays += 1
      if ((s.candles || []).length > 0 || (s.psychologyNotes || []).length > 0) {
        const cleaned: HomeworkSessionRecord = {
          ...s,
          orders: [],
          updatedAt: Date.now(),
        }
        await dbPut(cleaned)
        updatedToSync.push(cleaned)
      } else {
        await dbDelete(s.id)
        void homeworkApi.deleteSession(s.id).catch(() => {})
      }
    }

    if (updatedToSync.length === 1) {
      void homeworkApi.saveSession(updatedToSync[0]).catch(() => {})
    } else if (updatedToSync.length > 1) {
      void homeworkApi.bulkSaveSessions(updatedToSync).catch(() => {})
    }
    return clearedDays
  }, [])

  const handleClearSessionTrades = useCallback(
    async (id: string) => {
      const existing = await dbGet(id)
      if (!existing) return
      if ((existing.candles || []).length > 0 || (existing.psychologyNotes || []).length > 0) {
        const cleaned: HomeworkSessionRecord = {
          ...existing,
          orders: [],
          updatedAt: Date.now(),
        }
        await dbPut(cleaned)
        void homeworkApi.saveSession(cleaned).catch(() => {})
        await reloadVault()
        notify(
          `Removed trades for ${existing.symbol} (${existing.dateLabel || existing.dateISO}) — kept 1m candles`,
          'ok'
        )
      } else {
        await dbDelete(id)
        void homeworkApi.deleteSession(id).catch(() => {})
        await reloadVault()
        notify(
          `Removed trades session ${existing.symbol} (${existing.dateLabel || existing.dateISO})`,
          'ok'
        )
      }
    },
    [notify, reloadVault]
  )

  const handleClearAllTrades = useCallback(async () => {
    if (
      !window.confirm(
        'Clear stored trades across all days? Your stored 1-minute candle history and psychology notes will be kept.'
      )
    ) {
      return
    }
    const count = await clearAllTradesSilent()
    clearSelection()
    await reloadVault()
    notify(
      count > 0
        ? `Cleared past trades from ${count} day(s) — 1m candle history preserved`
        : 'No stored trades to clear',
      'ok'
    )
  }, [clearAllTradesSilent, clearSelection, notify, reloadVault])

  // Shared helper to merge & persist a single or multi-day Trades-Only JSON batch
  const saveNormalizedTradesBatch = useCallback(
    async (
      batch: NormalizedTradesSession[],
      needCandles: Array<{ symbol: string; exchange: string; dateISO: string }>
    ): Promise<HomeworkSessionRecord[]> => {
      const saved: HomeworkSessionRecord[] = []
      for (const norm of batch) {
        const id = `${norm.symbol}::${norm.dateISO}`
        const existing = await dbGet(id)
        const rec: HomeworkSessionRecord = {
          id,
          symbol: norm.symbol,
          exchange: norm.exchange || existing?.exchange || inferExchangeForSymbol(norm.symbol),
          dateISO: norm.dateISO,
          dateLabel: formatDateLabel(norm.dateISO),
          currencySymbol: norm.currencySymbol,
          lotSize: norm.lotSize,
          hasRawCandles: existing?.hasRawCandles || false,
          candles: existing?.candles || [],
          orders: norm.orders,
          psychologyNotes: norm.psychologyNotes.length
            ? norm.psychologyNotes
            : existing?.psychologyNotes || [],
          updatedAt: Date.now(),
        }
        await dbPut(rec)
        saved.push(rec)
        if (!rec.candles.length) {
          needCandles.push({
            symbol: rec.symbol,
            exchange: rec.exchange || norm.exchange,
            dateISO: rec.dateISO,
          })
        }
      }

      if (saved.length === 1) {
        void homeworkApi.saveSession(saved[0]).catch(() => {})
      } else if (saved.length > 1) {
        void homeworkApi.bulkSaveSessions(saved).catch(() => {})
      }
      return saved
    },
    []
  )

  // File Importer (Daily JSON, Trades-Only JSON, Legacy HTML, Raw 1m CSV/JSON, Backup)
  const handleImportFiles = useCallback(
    async (fileList: FileList | File[], csvSymbolOverride: string, clearPastTrades = false) => {
      const files = Array.from(fileList || [])
      if (!files.length) return

      let lastSym: string | null = null
      let lastDate: string | null = null
      let clearedPast = false
      const summaryMsgs: string[] = []
      const needCandles: Array<{ symbol: string; exchange: string; dateISO: string }> = []

      for (const file of files) {
        try {
          const text = await file.text()
          const lower = file.name.toLowerCase()

          if (lower.endsWith('.html') || lower.endsWith('.htm')) {
            const payload = extractSessionFromHtml(text) as {
              meta?: { symbol?: string; date?: string; currencySymbol?: string; lotSize?: number }
              candles: HomeworkCandleTuple[]
              orders?: HomeworkOrderTuple[]
              psychologyNotes?: PsychologyNoteInput[]
            }
            const rec = await ingestSessionPayload(payload)
            void homeworkApi.saveSession(rec).catch(() => {})
            lastSym = rec.symbol
            lastDate = rec.dateISO
            summaryMsgs.push(`${rec.dateLabel} (HTML: ${rec.orders.length} orders)`)
            continue
          }

          if (lower.endsWith('.csv') || lower.endsWith('.txt')) {
            const parsed = parseRawMinuteData(text, file.name, csvSymbolOverride, activeSymbol)
            const res = await ingestRawMinuteImport(parsed)
            void homeworkApi.bulkSaveSessions(res.saved).catch(() => {})
            lastSym = res.symbol
            const dates = Array.from(parsed.byDate.keys()).sort()
            if (dates.length) lastDate = dates[dates.length - 1]
            summaryMsgs.push(
              `${res.symbol}: ${res.totalBars} bars across ${res.daysAdded + res.daysUpgraded}d`
            )
            continue
          }

          const json = JSON.parse(text)
          if (json && json.type === 'THP_MASTER_BACKUP' && Array.isArray(json.sessions)) {
            const restored: HomeworkSessionRecord[] = []
            for (const s of json.sessions) {
              if (s && s.id && s.symbol && s.dateISO) {
                await dbPut(s)
                restored.push(s)
              }
            }
            void homeworkApi.bulkSaveSessions(restored).catch(() => {})
            if (json.prefs) {
              const merged = { ...getDefaultPrefs(), ...json.prefs }
              setPrefs(merged)
              savePrefs(merged)
            }
            summaryMsgs.push(`Restored backup (${json.sessions.length} sessions)`)
            continue
          }

          if (json && json.meta && Array.isArray(json.candles) && Array.isArray(json.orders)) {
            const rec = await ingestSessionPayload(json)
            void homeworkApi.saveSession(rec).catch(() => {})
            lastSym = rec.symbol
            lastDate = rec.dateISO
            summaryMsgs.push(`${rec.dateLabel} (${rec.orders.length} orders)`)
            continue
          }

          // Trades-Only JSON detection (single day, multi-day array, or raw orders array)
          const firstElem = Array.isArray(json) && json.length > 0 ? json[0] : null
          const isTradesOnly =
            (json && (Array.isArray(json.orders) || Array.isArray(json.trades)) && !json.candles) ||
            (Array.isArray(json) &&
              json.length > 0 &&
              (Array.isArray(firstElem)
                ? firstElem.length >= 9
                : typeof firstElem === 'object' &&
                  firstElem !== null &&
                  !Array.isArray((firstElem as Record<string, unknown>).candles) &&
                  ('orders' in firstElem ||
                    'trades' in firstElem ||
                    'contract' in firstElem ||
                    'action' in firstElem)))

          if (isTradesOnly) {
            const batch = normalizeTradesOnlyBatch(json, {
              symbol: csvSymbolOverride || activeSymbol || undefined,
              dateISO: activeDateISO || undefined,
            })
            if (clearPastTrades && !clearedPast) {
              await clearAllTradesSilent()
              clearedPast = true
            }
            const saved = await saveNormalizedTradesBatch(batch, needCandles)
            if (saved.length) {
              const newest = saved[saved.length - 1]
              lastSym = newest.symbol
              lastDate = newest.dateISO
              const totalOrders = saved.reduce((sum, s) => sum + s.orders.length, 0)
              summaryMsgs.push(
                saved.length === 1
                  ? `${saved[0].dateLabel} (Trades JSON: ${totalOrders} orders)`
                  : `${saved.length} days (Trades JSON: ${totalOrders} orders)`
              )
            }
            continue
          }

          // Fallback: Raw 1m OHLC JSON
          const parsed = parseRawMinuteData(text, file.name, csvSymbolOverride, activeSymbol)
          const res = await ingestRawMinuteImport(parsed)
          void homeworkApi.bulkSaveSessions(res.saved).catch(() => {})
          lastSym = res.symbol
          const dates = Array.from(parsed.byDate.keys()).sort()
          if (dates.length) lastDate = dates[dates.length - 1]
          summaryMsgs.push(
            `${res.symbol}: ${res.totalBars} bars (${res.daysAdded + res.daysUpgraded}d)`
          )
        } catch (err) {
          notify(`Failed on ${file.name}: ${(err as Error).message}`, 'err')
        }
      }

      if (summaryMsgs.length) {
        notify(`Imported: ${summaryMsgs.slice(0, 3).join(' • ')}`, 'ok')
        await reloadVault(lastSym, lastDate)
      }

      if (prefs.autoDownloadCandles) {
        for (const item of needCandles) {
          await fetchOrAutoDownloadCandles(item)
        }
      }
    },
    [
      activeDateISO,
      activeSymbol,
      clearAllTradesSilent,
      fetchOrAutoDownloadCandles,
      notify,
      prefs.autoDownloadCandles,
      reloadVault,
      saveNormalizedTradesBatch,
    ]
  )

  // Paste Trades-Only JSON handler (from Screenshots, supports single or multi-day arrays)
  const handleSubmitTradesJson = useCallback(
    async (params: {
      rawText: string
      symbolOverride: string
      exchangeOverride: string
      dateOverride: string
      lotSizeOverride: number
      clearPastTrades?: boolean
    }) => {
      try {
        const parsed = JSON.parse(params.rawText)
        const batch = normalizeTradesOnlyBatch(parsed, {
          symbol: params.symbolOverride,
          exchange: params.exchangeOverride,
          dateISO: params.dateOverride,
          lotSize: params.lotSizeOverride,
        })
        if (params.clearPastTrades) {
          await clearAllTradesSilent()
        }
        const needCandles: Array<{ symbol: string; exchange: string; dateISO: string }> = []
        const saved = await saveNormalizedTradesBatch(batch, needCandles)
        if (!saved.length) {
          notify('No trade sessions found in JSON', 'err')
          return
        }

        const newest = saved[saved.length - 1]
        await reloadVault(newest.symbol, newest.dateISO)
        const totalOrders = saved.reduce((sum, s) => sum + s.orders.length, 0)
        if (saved.length === 1) {
          notify(
            `Ingested ${totalOrders} orders for ${newest.symbol} (${newest.dateLabel})`,
            'ok'
          )
        } else {
          notify(
            `Ingested ${totalOrders} orders across ${saved.length} days (${saved[0].dateISO} → ${newest.dateISO}) for ${newest.symbol}`,
            'ok'
          )
        }
        setVaultOpen(false)

        if (prefs.autoDownloadCandles && needCandles.length) {
          for (const item of needCandles) {
            await fetchOrAutoDownloadCandles(item)
          }
        }
      } catch (err) {
        notify(`Invalid Trades JSON: ${(err as Error).message}`, 'err')
      }
    },
    [
      clearAllTradesSilent,
      fetchOrAutoDownloadCandles,
      notify,
      prefs.autoDownloadCandles,
      reloadVault,
      saveNormalizedTradesBatch,
    ]
  )

  // Import Today's OpenAlgo Orderbook/Tradebook Groups
  const handleImportTodayGroups = useCallback(
    async (groups: TodayTradeGroup[]) => {
      let lastSym: string | null = null
      let lastDate: string | null = null

      for (const grp of groups) {
        const canonSym = canonicalHomeworkSymbol(grp.symbol) || grp.symbol
        const id = `${canonSym}::${grp.dateISO}`
        const existing = await dbGet(id)
        const rec: HomeworkSessionRecord = {
          id,
          symbol: canonSym,
          exchange: grp.exchange,
          dateISO: grp.dateISO,
          dateLabel: formatDateLabel(grp.dateISO),
          currencySymbol: '₹',
          lotSize: grp.lotSize || 65,
          hasRawCandles: existing?.hasRawCandles || false,
          candles: existing?.candles || [],
          orders: grp.orders,
          psychologyNotes: existing?.psychologyNotes || [],
          updatedAt: Date.now(),
        }
        await dbPut(rec)
        void homeworkApi.saveSession(rec).catch(() => {})
        lastSym = rec.symbol
        lastDate = rec.dateISO

        if ((!rec.candles || !rec.candles.length) && prefs.autoDownloadCandles) {
          await fetchOrAutoDownloadCandles({
            symbol: rec.symbol,
            exchange: rec.exchange || grp.exchange,
            dateISO: rec.dateISO,
          })
        }
      }
      await reloadVault(lastSym, lastDate)
    },
    [fetchOrAutoDownloadCandles, prefs.autoDownloadCandles, reloadVault]
  )

  const handleSyncTodayQuick = useCallback(async () => {
    setSyncingToday(true)
    try {
      const res = await homeworkApi.syncTodayTrades()
      const groups = res.groups || []
      if (!groups.length) {
        notify('No orders found in today’s OpenAlgo orderbook yet.', 'err')
        return
      }
      if (groups.length === 1) {
        await handleImportTodayGroups(groups)
        notify(
          `Synced ${groups[0].orders.length} orders for ${groups[0].symbol} (${res.mode})`,
          'ok'
        )
      } else {
        setVaultInitialTab('sync')
        setVaultOpen(true)
        notify(`Found ${groups.length} symbols in today’s orderbook — choose what to import.`, 'ok')
      }
    } catch (err) {
      const msg =
        (err as { response?: { data?: { message?: string } }; message?: string })?.response?.data
          ?.message ||
        (err as Error)?.message ||
        'Failed to sync today’s trades'
      notify(msg, 'err')
    } finally {
      setSyncingToday(false)
    }
  }, [handleImportTodayGroups, notify])

  // Global drag-and-drop
  useEffect(() => {
    const onDragEnter = (e: DragEvent) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
        dragCounterRef.current++
        setDragOverlay(true)
      }
    }
    const onDragOver = (e: DragEvent) => e.preventDefault()
    const onDragLeave = () => {
      dragCounterRef.current = Math.max(0, dragCounterRef.current - 1)
      if (dragCounterRef.current === 0) setDragOverlay(false)
    }
    const onDrop = (e: DragEvent) => {
      e.preventDefault()
      dragCounterRef.current = 0
      setDragOverlay(false)
      if (e.dataTransfer?.files?.length) {
        void handleImportFiles(e.dataTransfer.files, '')
      }
    }
    const onResize = () => setIsMobile(window.innerWidth <= 820)
    const onKeyDown = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA')) {
        return
      }
      if (e.key === 'Escape') {
        setSettingsOpen(false)
        setVaultOpen(false)
        clearSelection()
      }
    }

    window.addEventListener('dragenter', onDragEnter)
    window.addEventListener('dragover', onDragOver)
    window.addEventListener('dragleave', onDragLeave)
    window.addEventListener('drop', onDrop)
    window.addEventListener('resize', onResize)
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('dragenter', onDragEnter)
      window.removeEventListener('dragover', onDragOver)
      window.removeEventListener('dragleave', onDragLeave)
      window.removeEventListener('drop', onDrop)
      window.removeEventListener('resize', onResize)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [clearSelection, handleImportFiles])

  // Vertical splitter drag handler
  const startSplitterDrag = (e: React.MouseEvent) => {
    e.preventDefault()
    document.body.style.cursor = 'col-resize'
    const onMove = (ev: MouseEvent) => {
      const newW = Math.max(
        270,
        Math.min(Math.round(window.innerWidth * 0.72), window.innerWidth - ev.clientX)
      )
      setPrefs((p) => ({ ...p, sidebarWidth: newW }))
    }
    const onUp = () => {
      document.body.style.cursor = ''
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      setPrefs((p) => {
        savePrefs(p)
        return p
      })
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  return (
    <div className="flex flex-col h-full min-h-0 overflow-hidden bg-background">
      <Navbar fluid />

      <main className="flex-1 flex min-h-0 relative overflow-hidden">
        <HomeworkChartPane
          ref={chartRef}
          allSessions={allSessions}
          symbols={symbols}
          symbolOptions={symbolOptions}
          activeSymbol={activeSymbol}
          activeExchange={activeExchange}
          activeDateISO={activeDateISO}
          interval={interval}
          chartType={chartType}
          timeline={timeline}
          prefs={prefs}
          feedRevision={feedRevision}
          selectedOrderUid={selectedOrderUid}
          selectedRTId={selectedRTId}
          selectedPsyUid={selectedPsyUid}
          selectionBannerText={selectionBannerText}
          scopedExecCount={scopedStats.execCount}
          scopedCancCount={scopedStats.cancCount}
          scopedLots={scopedStats.lots}
          scopedRtCount={scopedStats.rtCount}
          scopedWins={scopedStats.wins}
          scopedLosses={scopedStats.losses}
          scopedGrossPnl={scopedStats.grossPnl}
          missingCandlesForActiveDay={missingCandlesForActiveDay}
          isAutoDownloading={isAutoDownloading}
          syncingToday={syncingToday}
          sidebarOpen={prefs.sidebarOpen}
          onSymbolChange={(sym, opt) => {
            clearSelection()
            const hasSession = allSessions.some((s) => s.symbol === sym)
            if (hasSession) {
              void reloadVault(sym, null)
            } else {
              const targetDate = opt?.last_date || opt?.first_date || activeDateISO || undefined
              void fetchOrAutoDownloadCandles({
                symbol: sym,
                exchange: opt?.exchange || inferExchangeForSymbol(sym),
                dateISO: targetDate,
              })
            }
          }}
          onDateChange={(d) => {
            setActiveDateISO(d)
            chartRef.current?.jumpToDate(d)
          }}
          onPrevDay={() => {
            const idx = timeline.dayBounds.findIndex((b) => b.dateISO === activeDateISO)
            if (idx > 0) {
              const d = timeline.dayBounds[idx - 1].dateISO
              setActiveDateISO(d)
              chartRef.current?.jumpToDate(d)
            }
          }}
          onNextDay={() => {
            const idx = timeline.dayBounds.findIndex((b) => b.dateISO === activeDateISO)
            if (idx >= 0 && idx < timeline.dayBounds.length - 1) {
              const d = timeline.dayBounds[idx + 1].dateISO
              setActiveDateISO(d)
              chartRef.current?.jumpToDate(d)
            }
          }}
          onIntervalChange={(nextInt) => {
            setIntervalState(nextInt)
            const mins = intervalToMinutes(nextInt)
            updatePrefs((p) => ({
              ...p,
              chartInterval: nextInt,
              ...(typeof mins === 'number' ? { timeframe: mins } : {}),
            }))
          }}
          onChartTypeChange={(nextType) => {
            setChartType(nextType)
            updatePrefs((p) => ({ ...p, chartType: nextType }))
          }}
          onClearSelection={clearSelection}
          onSelectOrder={focusOrder}
          onOpenVault={(tab = 'files') => {
            setVaultInitialTab(tab)
            setVaultOpen(true)
          }}
          onOpenOverlaySettings={() => setSettingsOpen(true)}
          onToggleSidebar={() =>
            updatePrefs((p) => ({ ...p, sidebarOpen: !p.sidebarOpen }))
          }
          onToggleVolume={() =>
            updatePrefs((p) => ({ ...p, volumeVisible: !p.volumeVisible }))
          }
          onToggleRail={() =>
            updatePrefs((p) => ({ ...p, railVisible: p.railVisible === false }))
          }
          onSyncToday={() => void handleSyncTodayQuick()}
          onLoadDemo={async () => {
            const created = await createDemoSessions()
            void homeworkApi.bulkSaveSessions(created).catch(() => {})
            await reloadVault('NIFTY 50 (DEMO)', '2026-11-27')
            notify('Loaded 2-day demo under "NIFTY 50 (DEMO)"', 'ok')
          }}
          onFetchMissingCandles={() => {
            if (activeSymbol && activeDateISO) {
              void fetchOrAutoDownloadCandles({
                symbol: activeSymbol,
                exchange: activeExchange,
                dateISO: activeDateISO,
                forceRefresh: true,
              })
            }
          }}
          onViewportChanged={() => {
            if (scope === 'visible') {
              const r = chartRef.current?.getVisibleBarRange()
              if (r) setVisibleRange(r)
            }
          }}
        />

        {prefs.sidebarOpen && !isMobile && (
          <HomeworkSidebarSplitter
            width={prefs.sidebarWidth}
            maxWidth={Math.max(
              270,
              Math.min(Math.round(window.innerWidth * 0.72), window.innerWidth - 270)
            )}
            onMouseDown={startSplitterDrag}
            onResize={(sidebarWidth) => updatePrefs((p) => ({ ...p, sidebarWidth }))}
            onReset={() => updatePrefs((p) => ({ ...p, sidebarWidth: 390 }))}
          />
        )}

        <HomeworkSidebar
          open={prefs.sidebarOpen}
          width={prefs.sidebarWidth}
          isMobile={isMobile}
          scope={scope}
          onScopeChange={(sc) => {
            setScope(sc)
            if (sc === 'visible') {
              const r = chartRef.current?.getVisibleBarRange()
              if (r) setVisibleRange(r)
            }
          }}
          activeTab={activeTab}
          onTabChange={setActiveTab}
          timeline={timeline}
          scopedOrders={scoped.orders}
          scopedRts={scoped.rts}
          scopedPsy={scoped.psy}
          activeDateISO={activeDateISO}
          selectedOrderUid={selectedOrderUid}
          selectedRTId={selectedRTId}
          selectedPsyUid={selectedPsyUid}
          onFocusOrder={focusOrder}
          onFocusRoundTrip={(id) => {
            stopReplay()
            focusRoundTrip(id)
          }}
          onFocusPsyNote={focusPsyNote}
          onAddPsyNote={handleAddPsyNote}
          onDeletePsyNote={handleDeletePsyNote}
          chargesPerOrder={prefs.chargesPerOrder}
          onChargesChange={(val) => updatePrefs((p) => ({ ...p, chargesPerOrder: val }))}
          replayPlaying={replayPlaying}
          replayIdx={replayIdx}
          replaySpeed={replaySpeed}
          onReplayPrev={() => {
            stopReplay()
            stepReplay(-1)
          }}
          onReplayNext={() => {
            stopReplay()
            stepReplay(1)
          }}
          onReplayToggle={toggleReplay}
          onReplaySpeedToggle={() => {
            setReplaySpeed((sp) => (sp === 1 ? 2 : 1))
            if (replayPlaying) stopReplay()
          }}
        />
      </main>

      <HomeworkSettingsModal
        open={settingsOpen}
        prefs={prefs}
        onClose={() => setSettingsOpen(false)}
        onUpdatePrefs={(updater) => updatePrefs(updater)}
        onResetDefaults={() => {
          const def = { ...getDefaultPrefs(), lastSymbol: prefs.lastSymbol }
          setPrefs(def)
          savePrefs(def)
        }}
      />

      <HomeworkVaultModal
        open={vaultOpen}
        initialTab={vaultInitialTab}
        allSessions={allSessions}
        symbolOptions={symbolOptions}
        activeSymbol={activeSymbol}
        activeDateISO={activeDateISO}
        onClose={() => setVaultOpen(false)}
        onImportFiles={handleImportFiles}
        onSubmitTradesJson={handleSubmitTradesJson}
        onSyncOpenAlgoToday={async () => {
          const res = await homeworkApi.syncTodayTrades()
          return res.groups || []
        }}
        onImportTodayGroups={handleImportTodayGroups}
        onDownloadHistorifyRange={fetchOrAutoDownloadCandles}
        onJumpToSession={(sym, date) => void reloadVault(sym, date)}
        onClearSessionTrades={handleClearSessionTrades}
        onClearAllTrades={handleClearAllTrades}
        onDeleteSession={async (id) => {
          await dbDelete(id)
          void homeworkApi.deleteSession(id).catch(() => {})
          await reloadVault()
          notify('Session deleted from vault', 'ok')
        }}
        onExportBackup={() => {
          const payload = {
            type: 'THP_MASTER_BACKUP',
            version: 1,
            exportedAt: new Date().toISOString(),
            prefs,
            sessions: allSessions,
          }
          const blob = new Blob([JSON.stringify(payload)], { type: 'application/json' })
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a')
          a.href = url
          a.download = `Trading_Homework_Vault_Backup_${parseDateToISO()}.json`
          a.click()
          URL.revokeObjectURL(url)
          notify(`Exported backup (${allSessions.length} sessions)`, 'ok')
        }}
        onLoadDemo={async () => {
          const created = await createDemoSessions()
          void homeworkApi.bulkSaveSessions(created).catch(() => {})
          await reloadVault('NIFTY 50 (DEMO)', '2026-11-27')
          notify('Loaded 2-day demo under "NIFTY 50 (DEMO)"', 'ok')
        }}
        onWipeVault={async () => {
          if (
            !window.confirm(
              'Delete ALL stored sessions and candle history from IndexedDB and OpenAlgo Homework DB?'
            )
          ) {
            return
          }
          await dbClear()
          void homeworkApi.clearSessions().catch(() => {})
          autoAttemptedRef.current.clear()
          await reloadVault()
          notify('Vault cleared', 'ok')
        }}
        onNotify={notify}
      />

      {dragOverlay && (
        <div className="fixed inset-0 z-80 bg-black/85 flex items-center justify-center pointer-events-none">
          <div className="border-2 border-dashed border-white rounded-xl px-12 py-9 text-center bg-[#0f0f0f]/95">
            <div className="text-base font-semibold text-white mb-1.5">
              Drop to Ingest into Trading Homework Vault
            </div>
            <div className="text-xs text-neutral-400">
              Session .json • Trades-Only .json • Legacy .html • Minute .csv • Backup .json
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

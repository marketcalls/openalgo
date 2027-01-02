/**
 * useMarketData - Hook for real-time market data via shared WebSocket connection
 *
 * This hook delegates to the MarketDataManager singleton via MarketDataContext,
 * ensuring a single WebSocket connection is shared across all components.
 *
 * API is backward-compatible with the original implementation.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMarketDataContextOptional } from '@/contexts/MarketDataContext'
import { MarketDataManager, type SubscriptionMode, type SymbolData } from '@/lib/MarketDataManager'

// Re-export types for backward compatibility
export type { DepthLevel, MarketData, SymbolData } from '@/lib/MarketDataManager'

interface UseMarketDataOptions {
  symbols: Array<{ symbol: string; exchange: string }>
  mode?: SubscriptionMode
  enabled?: boolean
  autoReconnect?: boolean
  /** Publish ticks at most once per this many milliseconds */
  throttleMs?: number
}

/** Four updates a second reads as live and leaves the page free for clicks. */
const DEFAULT_TICK_THROTTLE_MS = 250

interface UseMarketDataReturn {
  data: Map<string, SymbolData>
  isConnected: boolean
  isAuthenticated: boolean
  isConnecting: boolean
  isPaused: boolean
  isFallbackMode: boolean
  connectionEpoch: number
  error: string | null
  connect: () => Promise<void>
  disconnect: () => void
}

export function useMarketData({
  symbols,
  mode = 'LTP',
  enabled = true,
  autoReconnect = true,
  throttleMs = DEFAULT_TICK_THROTTLE_MS,
}: UseMarketDataOptions): UseMarketDataReturn {
  // Try to get context (may be null if used outside provider, e.g., WebSocketTest page)
  const context = useMarketDataContextOptional()

  // Use context manager if available, otherwise get singleton directly (for standalone use)
  const managerRef = useRef<MarketDataManager>(context?.manager ?? MarketDataManager.getInstance())

  const [marketData, setMarketData] = useState<Map<string, SymbolData>>(new Map())
  const [connectionState, setConnectionState] = useState({
    isConnected: context?.isConnected ?? false,
    isAuthenticated: context?.isAuthenticated ?? false,
    isPaused: context?.isPaused ?? false,
    isFallbackMode: context?.isFallbackMode ?? false,
    connectionEpoch: context?.connectionEpoch ?? managerRef.current.getState().connectionEpoch,
    error: context?.error ?? null,
  })

  // Track if we're in the process of connecting
  const [isConnecting, setIsConnecting] = useState(false)

  // Stable symbol key for dependency tracking
  const symbolsKey = useMemo(
    () =>
      symbols
        .map((s) => `${s.exchange}:${s.symbol}`)
        .sort()
        .join(','),
    [symbols]
  )

  // Configure autoReconnect on the manager
  useEffect(() => {
    const manager = managerRef.current
    manager.setAutoReconnect(autoReconnect)
  }, [autoReconnect])

  // Subscribe to connection state changes
  useEffect(() => {
    const manager = managerRef.current
    const unsubscribe = manager.addStateListener((state) => {
      setConnectionState({
        isConnected: state.isConnected,
        isAuthenticated: state.isAuthenticated,
        isPaused: state.isPaused,
        isFallbackMode: state.isFallbackMode,
        connectionEpoch: state.connectionEpoch,
        error: state.error,
      })
      setIsConnecting(
        state.connectionState === 'connecting' || state.connectionState === 'authenticating'
      )
    })

    return unsubscribe
  }, [])

  // Subscribe to symbols when enabled
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-subscribe only when the symbol set (symbolsKey) or mode changes; depending on the `symbols` array identity would re-subscribe every render, and depending on connectionState would tear down/rebuild all subscriptions on each connect/pause flip. The auto-connect check intentionally reads current connectionState without re-firing. // react-doctor-disable-next-line react-doctor/effect-needs-cleanup -- each subscribe handle is kept in unsubscribes and called by the returned cleanup
  useEffect(() => {
    if (!enabled || symbols.length === 0) {
      // Clear data when disabled
      setMarketData(new Map())
      return
    }

    const manager = managerRef.current

    // Auto-connect if not connected (manager handles deduplication)
    if (!connectionState.isConnected && !connectionState.isPaused) {
      manager.connect()
    }

    // Ticks waiting to be published, latest per symbol. They are published from a
    // timer, never from inside the socket handler: queued socket messages run
    // before React's next task, so publishing there leaves React no gap in which
    // to start a pending page change.
    const pending = new Map<string, SymbolData>()
    let flushTimer: ReturnType<typeof setTimeout> | undefined
    let lastFlush = 0
    const flush = () => {
      flushTimer = undefined
      lastFlush = Date.now()
      const batch = Array.from(pending)
      pending.clear()
      setMarketData((prev) => {
        const updated = new Map(prev)
        for (const [key, data] of batch) updated.set(key, data)
        return updated
      })
    }

    // Subscribe to each symbol
    const unsubscribes: Array<() => void> = []

    for (const { symbol, exchange } of symbols) {
      const unsubscribe = manager.subscribe(symbol, exchange, mode, (data: SymbolData) => {
        pending.set(`${data.exchange}:${data.symbol}`, data)
        // The first tick after a quiet spell goes out at once
        flushTimer ??= setTimeout(flush, Math.max(0, lastFlush + throttleMs - Date.now()))
      })
      unsubscribes.push(unsubscribe)

      // Initialize with cached data if available
      const cached = manager.getCachedData(symbol, exchange)
      if (cached) {
        const key = `${exchange}:${symbol}`
        setMarketData((prev) => {
          const updated = new Map(prev)
          updated.set(key, cached)
          return updated
        })
      }
    }

    return () => {
      clearTimeout(flushTimer)
      // Unsubscribe from all symbols
      unsubscribes.forEach((unsub) => unsub())
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- re-subscribes only when the symbol set (symbolsKey), mode or throttle changes; the symbols array identity changes every render, and the auto-connect check reads connectionState without re-firing
  }, [enabled, symbolsKey, mode, throttleMs])

  // Connect function (for manual connection)
  const connect = useCallback(async () => {
    await managerRef.current.connect()
  }, [])

  // Disconnect function (note: this disconnects the shared connection)
  const disconnect = useCallback(() => {
    managerRef.current.disconnect()
  }, [])

  return {
    data: marketData,
    isConnected: connectionState.isConnected,
    isAuthenticated: connectionState.isAuthenticated,
    isConnecting,
    isPaused: connectionState.isPaused,
    isFallbackMode: connectionState.isFallbackMode,
    connectionEpoch: connectionState.connectionEpoch,
    error: connectionState.error,
    connect,
    disconnect,
  }
}

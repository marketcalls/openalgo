import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { fetchCSRFToken } from '@/api/client'
import { OrderUpdatesPanel } from '@/components/developer/OrderUpdatesPanel'
import { type MarketData, QuoteCard } from '@/components/developer/QuoteCard'
import {
  ConsoleEmpty,
  ConsoleLine,
  ConsolePanel,
  StatCell,
  StatStrip,
  StreamBand,
} from '@/components/developer/StreamParts'
import { SymbolsPanel } from '@/components/developer/SymbolsPanel'
import { formatPrice } from '@/components/developer/streamFormat'
import { RULE } from '@/components/developer/streamStyles'
import { Button } from '@/components/ui/button'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { TABLET_UP_QUERY } from '@/lib/breakpoints'
import { readJsonReply } from '@/lib/jsonReply'
import { cn, makeFormatCurrency } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

interface SearchResult {
  symbol: string
  name: string
  exchange: string
  token: string
}

interface SymbolData {
  symbol: string
  exchange: string
  data: MarketData
  subscriptions: Set<string>
  lastUpdate?: number
}

interface OrderUpdate {
  orderid: string
  symbol: string
  exchange: string
  action: string
  quantity: number
  pricetype: string
  product: string
  order_status: string
  filled_quantity: number
  pending_quantity: number
  average_price: number
  rejection_reason: string
  broker: string
  mode: string
  receivedAt: number
  /** Assigned on arrival: the row's identity while the list is trimmed. */
  id: number
}

interface LogEntry {
  /** Assigned when logged: the line's identity while the log is trimmed. */
  id: number
  timestamp: string
  message: string
  type: 'info' | 'success' | 'error' | 'data' | 'warn'
}

// EXCHANGES is now dynamic — provided by useSupportedExchanges() hook

/*
 * From 768 the page is two columns: the counts, symbols and console at the
 * left, the market cards at the right. On a tablet the page scrolls and Order
 * Updates runs under both columns; from 1280 the page fills the body between
 * the top bar and the status strip, the cards and the console scroll inside,
 * and Order Updates sits under the cards. A phone stacks them, console last.
 *
 * The DOM follows what is drawn, row by row: from 768 the controls, the
 * cards, the console and then Order Updates; on a phone the console comes
 * after Order Updates. No CSS order is used.
 */
const BODY_GRID = cn(
  'grid min-h-0 flex-1 grid-cols-1',
  "md:grid-cols-[300px_minmax(0,1fr)] md:grid-rows-[auto_1fr_auto] md:[grid-template-areas:'controls_cards''console_cards''orders_orders']",
  "xl:grid-cols-[360px_minmax(0,1fr)] xl:grid-rows-[auto_minmax(0,1fr)_180px] xl:[grid-template-areas:'controls_cards''console_cards''console_orders']"
)

/** From 1280 the page is the height the frame leaves (--frame-h), and its panels scroll inside. */
const BODY_HEIGHT = 'xl:h-[calc(100dvh-var(--frame-h))]'

/**
 * The symbol to send for a depth level. The 50 and 200-level feeds are asked for
 * with a suffix, which also keeps them apart from the plain symbol's LTP and
 * Quote: those feeds carry no last price of their own.
 */
const depthSymbol = (symbol: string, depthLevel: number) =>
  depthLevel >= 50 ? `${symbol}:${depthLevel}` : symbol

interface WebSocketTestProps {
  depthLevel?: number
}

export default function WebSocketTest({ depthLevel = 5 }: WebSocketTestProps) {
  const wide = useMediaQuery(TABLET_UP_QUERY)
  const { user } = useAuthStore()
  const { tradingExchanges } = useSupportedExchanges()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  // Connection state - INDEPENDENT WebSocket (not shared with MarketDataManager)
  // This page needs its own connection for testing/debugging purposes
  const [isConnected, setIsConnected] = useState(false)
  const [isConnecting, setIsConnecting] = useState(false)
  const [isAuthenticated, setIsAuthenticated] = useState(false)
  const [autoReconnect, setAutoReconnect] = useState(true)
  const socketRef = useRef<WebSocket | null>(null)
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mountedRef = useRef(false)
  // Messages waiting to be handled. They are handled from a timer, a batch at a
  // time: setting state inside the socket handler leaves React no gap in which to
  // start a pending page change.
  const inboxRef = useRef<string[]>([])
  const inboxTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (inboxTimerRef.current) clearTimeout(inboxTimerRef.current)
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current)
        reconnectTimeoutRef.current = null
      }
      if (socketRef.current) {
        const socket = socketRef.current
        socketRef.current = null
        socket.close(1000, 'Page unmount')
      }
    }
  }, [])

  // Metrics
  const [messageCount, setMessageCount] = useState(0)
  const [lastMessageTime, setLastMessageTime] = useState<number | null>(null)

  // Symbol management
  const [activeSymbols, setActiveSymbols] = useState<Map<string, SymbolData>>(new Map())
  const [searchQuery, setSearchQuery] = useState('')
  const [searchExchange, setSearchExchange] = useState('')
  const [searchResults, setSearchResults] = useState<SearchResult[]>([])
  const [showSearchResults, setShowSearchResults] = useState(false)
  const [isSearching, setIsSearching] = useState(false)
  const [expandedDepths, setExpandedDepths] = useState<Set<string>>(new Set())
  const [expandedCards, setExpandedCards] = useState<Set<string>>(new Set())

  // UI state
  const [showRawLogs, setShowRawLogs] = useState(false)
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [rawMessages, setRawMessages] = useState<Array<{ id: number; text: string }>>([])

  // Order updates (account-level stream, no symbols)
  const [ordersSubscribed, setOrdersSubscribed] = useState(false)
  const [orderUpdates, setOrderUpdates] = useState<OrderUpdate[]>([])
  const logContainerRef = useRef<HTMLDivElement>(null)
  const searchInputRef = useRef<HTMLDivElement>(null)

  // Logging. Each entry gets an id as it is logged, since the lists drop their
  // oldest entries and an index would then name a different line every time.
  const entrySeq = useRef(0)
  const logEvent = useCallback((message: string, type: LogEntry['type'] = 'info') => {
    const timestamp = new Date().toLocaleTimeString('en-IN', { hour12: false })
    const id = ++entrySeq.current
    setLogs((prev) => [...prev.slice(-199), { id, timestamp, message, type }])
  }, [])

  const logRaw = useCallback((data: string) => {
    const timestamp = new Date().toLocaleTimeString('en-IN', { hour12: false })
    const id = ++entrySeq.current
    setRawMessages((prev) => [...prev.slice(-99), { id, text: `[${timestamp}] ${data}` }])
  }, [])

  // CSRF token
  const getCsrfToken = useCallback(async () => fetchCSRFToken(), [])

  // WebSocket connection
  const connectWebSocket = async () => {
    if (socketRef.current?.readyState === WebSocket.OPEN) {
      logEvent('Already connected', 'warn')
      return
    }

    setIsConnecting(true)
    logEvent('Initiating connection...', 'info')

    try {
      const csrfToken = await getCsrfToken()
      const configResponse = await fetch('/api/websocket/config', {
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const configData = await readJsonReply(configResponse)

      if (!mountedRef.current) return
      if (configData.status !== 'success') throw new Error('Config fetch failed')

      const wsUrl = configData.websocket_url
      logEvent(`Connecting to ${wsUrl}`, 'info')

      // Stored the moment it exists, so the unmount cleanup can always close it.
      socketRef.current = new WebSocket(wsUrl)
      const socket = socketRef.current

      socket.onopen = async () => {
        logEvent('Connection established', 'success')
        setIsConnected(true)
        setIsConnecting(false)

        try {
          const authCsrfToken = await getCsrfToken()
          const apiKeyResponse = await fetch('/api/websocket/apikey', {
            headers: { 'X-CSRFToken': authCsrfToken },
            credentials: 'include',
          })
          const apiKeyData = await readJsonReply(apiKeyResponse)

          if (apiKeyData.status === 'success' && apiKeyData.api_key) {
            socket.send(JSON.stringify({ action: 'authenticate', api_key: apiKeyData.api_key }))
            logEvent('Auth request sent', 'info')
          } else {
            logEvent('No API key found - visit /apikey', 'error')
          }
        } catch (err) {
          logEvent(`Auth error: ${err}`, 'error')
        }
      }

      socket.onclose = (event) => {
        if (!mountedRef.current || socketRef.current !== socket) return
        socketRef.current = null
        drainInbox()
        setIsConnected(false)
        setIsConnecting(false)
        setIsAuthenticated(false)
        setOrdersSubscribed(false)
        logEvent(`Disconnected (code: ${event.code})`, event.wasClean ? 'info' : 'error')

        if (autoReconnect && !event.wasClean) {
          logEvent('Auto-reconnect in 3s...', 'warn')
          reconnectTimeoutRef.current = setTimeout(connectWebSocket, 3000)
        }
      }

      socket.onerror = () => {
        logEvent('Connection error', 'error')
        setIsConnecting(false)
      }

      socket.onmessage = (event) => {
        inboxRef.current.push(event.data)
        inboxTimerRef.current ??= setTimeout(drainInbox, 250)
      }
    } catch (err) {
      logEvent(`Connection failed: ${err}`, 'error')
      setIsConnecting(false)
    }
  }

  const disconnectWebSocket = () => {
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current)
      reconnectTimeoutRef.current = null
    }
    if (socketRef.current) {
      socketRef.current.close(1000, 'User disconnect')
      socketRef.current = null
    }
    drainInbox()
    setIsConnected(false)
    setIsAuthenticated(false)
    logEvent('Disconnected by user', 'info')
  }

  // Message handler
  const handleMessage = useCallback(
    (data: Record<string, unknown>) => {
      const type = (data.type || data.status) as string

      switch (type) {
        case 'auth':
          if (data.status === 'success') {
            setIsAuthenticated(true)
            logEvent(`Authenticated: ${data.user_id} @ ${data.broker}`, 'success')
          } else {
            logEvent(`Auth failed: ${data.message}`, 'error')
          }
          break

        case 'market_data': {
          // Normalize symbol by removing :200/:50/:30/:20 suffix for matching
          let symbol = (data.symbol as string).toUpperCase()
          // Strip depth level suffix (e.g., RELIANCE:50 -> RELIANCE)
          symbol = symbol.replace(/:(?:200|50|30|20)$/, '')
          const exchange = data.exchange as string
          const mode = data.mode as number
          const marketData = (data.data || {}) as MarketData

          setActiveSymbols((prev) => {
            const key = `${exchange}:${symbol}`
            const existing = prev.get(key)
            if (!existing) return prev

            const updated = new Map(prev)
            const newData = { ...existing.data }

            // Scalar fields (LTP/OHLC/volume/change/timestamp) may arrive in
            // any tick mode — Kite "full", Fyers SymbolUpdate, Upstox V3, and
            // Dhan all include LTP+OHLC in their depth-mode payloads. Merge
            // unconditionally with `??` fallback so a client subscribed to
            // both LTP and Depth on the same symbol still sees LTP updates
            // after the proxy upgrades the broker subscription to mode 3.
            Object.assign(newData, {
              ltp: marketData.ltp ?? newData.ltp,
              open: marketData.open ?? newData.open,
              high: marketData.high ?? newData.high,
              low: marketData.low ?? newData.low,
              close: marketData.close ?? newData.close,
              volume: marketData.volume ?? newData.volume,
              change: marketData.change ?? newData.change,
              change_percent: marketData.change_percent ?? newData.change_percent,
              timestamp: marketData.timestamp ?? newData.timestamp,
            })

            if (mode === 3 && marketData.depth) {
              newData.depth = marketData.depth
            }

            updated.set(key, { ...existing, data: newData, lastUpdate: Date.now() })
            return updated
          })
          break
        }

        case 'subscribe':
          logEvent(
            data.status === 'success' ? 'Subscribed' : `Sub error: ${data.message}`,
            data.status === 'success' ? 'success' : 'error'
          )
          break

        case 'unsubscribe':
          logEvent('Unsubscribed', 'info')
          break

        case 'subscribe_orders':
          if (data.status === 'success') {
            setOrdersSubscribed(true)
            logEvent('Subscribed to order updates', 'success')
          } else {
            logEvent(`Order sub error: ${data.message}`, 'error')
          }
          break

        case 'unsubscribe_orders':
          setOrdersSubscribed(false)
          logEvent('Unsubscribed from order updates', 'info')
          break

        case 'order_update': {
          const update: OrderUpdate = {
            orderid: String(data.orderid ?? ''),
            symbol: String(data.symbol ?? ''),
            exchange: String(data.exchange ?? ''),
            action: String(data.action ?? ''),
            quantity: Number(data.quantity ?? 0),
            pricetype: String(data.pricetype ?? ''),
            product: String(data.product ?? ''),
            order_status: String(data.order_status ?? ''),
            filled_quantity: Number(data.filled_quantity ?? 0),
            pending_quantity: Number(data.pending_quantity ?? 0),
            average_price: Number(data.average_price ?? 0),
            rejection_reason: String(data.rejection_reason ?? ''),
            broker: String(data.broker ?? ''),
            mode: String(data.mode ?? ''),
            receivedAt: Date.now(),
            id: ++entrySeq.current,
          }
          setOrderUpdates((prev) => [update, ...prev].slice(0, 100))
          logEvent(
            `Order ${update.orderid} ${update.order_status}${update.symbol ? ` (${update.symbol})` : ''}`,
            update.order_status === 'rejected' ? 'error' : 'data'
          )
          break
        }

        case 'error':
          logEvent(`Error: ${data.message}`, 'error')
          break
      }
    },
    [logEvent]
  )

  const drainInbox = () => {
    if (inboxTimerRef.current) clearTimeout(inboxTimerRef.current)
    inboxTimerRef.current = null
    const batch = inboxRef.current.splice(0)
    if (batch.length === 0) return
    setMessageCount((c) => c + batch.length)
    setLastMessageTime(Date.now())
    for (const raw of batch) {
      logRaw(raw)
      try {
        handleMessage(JSON.parse(raw))
      } catch {
        logEvent('Parse error', 'error')
      }
    }
  }

  // Order-update stream toggle (account-level, no symbols)
  const toggleOrderUpdates = () => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) {
      showToast.error('Not connected')
      return
    }
    const action = ordersSubscribed ? 'unsubscribe_orders' : 'subscribe_orders'
    socketRef.current.send(JSON.stringify({ action }))
    logEvent(
      ordersSubscribed ? 'Unsubscribing order updates...' : 'Subscribing order updates...',
      'info'
    )
  }

  // Subscription controls
  const subscribe = (symbol: string, exchange: string, mode: string) => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) {
      showToast.error('Not connected')
      return
    }

    // Build subscription message
    const subscribeMessage: Record<string, unknown> = {
      action: 'subscribe',
      symbols: [
        { symbol: mode === 'Depth' ? depthSymbol(symbol, depthLevel) : symbol, exchange },
      ],
      mode,
    }

    // Add depth level for Depth mode
    if (mode === 'Depth' && depthLevel > 5) {
      subscribeMessage.depth = depthLevel
    }

    socketRef.current.send(JSON.stringify(subscribeMessage))

    setActiveSymbols((prev) => {
      const key = `${exchange}:${symbol}`
      const existing = prev.get(key)
      if (!existing) return prev
      const updated = new Map(prev)
      const newSubs = new Set(existing.subscriptions)
      newSubs.add(mode)
      updated.set(key, { ...existing, subscriptions: newSubs })
      return updated
    })

    logEvent(`Sub: ${exchange}:${symbol} [${mode}]`, 'info')
  }

  const unsubscribe = (symbol: string, exchange: string, mode: string) => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) return

    const modeMap: Record<string, number> = { LTP: 1, Quote: 2, Depth: 3 }
    const unsubscribeMessage: Record<string, unknown> = {
      action: 'unsubscribe',
      symbols: [
        {
          symbol: mode === 'Depth' ? depthSymbol(symbol, depthLevel) : symbol,
          exchange,
          mode: modeMap[mode],
        },
      ],
      mode,
    }

    // Add depth level for Depth mode
    if (mode === 'Depth' && depthLevel > 5) {
      unsubscribeMessage.depth = depthLevel
    }

    socketRef.current.send(JSON.stringify(unsubscribeMessage))

    setActiveSymbols((prev) => {
      const key = `${exchange}:${symbol}`
      const existing = prev.get(key)
      if (!existing) return prev
      const updated = new Map(prev)
      const newSubs = new Set(existing.subscriptions)
      newSubs.delete(mode)
      updated.set(key, { ...existing, subscriptions: newSubs })
      return updated
    })
  }

  const subscribeAll = (mode: string) => {
    if (activeSymbols.size === 0) {
      showToast.error('Add symbols first')
      return
    }
    activeSymbols.forEach((_, key) => {
      const [exchange, symbol] = key.split(':')
      subscribe(symbol, exchange, mode)
    })
  }

  const unsubscribeAll = () => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) return
    socketRef.current.send(JSON.stringify({ action: 'unsubscribe_all' }))
    setActiveSymbols((prev) => {
      const updated = new Map(prev)
      updated.forEach((v, k) => updated.set(k, { ...v, subscriptions: new Set() }))
      return updated
    })
    logEvent('Unsubscribed all', 'info')
  }

  // Search
  const performSearch = useCallback(async (query: string, exchange: string) => {
    if (query.length < 2) {
      setSearchResults([])
      setShowSearchResults(false)
      return
    }

    setIsSearching(true)
    try {
      const params = new URLSearchParams({ q: query })
      if (exchange && exchange !== '_all') params.append('exchange', exchange)

      const response = await fetch(`/search/api/search?${params}`, { credentials: 'include' })
      // A failed search is not an empty one: drop the list rather than
      // showing it as no matches.
      if (!response.ok) throw new Error('Search unavailable')
      const data = await response.json()
      setSearchResults((data.results || []).slice(0, 8))
      setShowSearchResults(true)
    } catch (_err) {
      setSearchResults([])
    } finally {
      setIsSearching(false)
    }
  }, [])

  useEffect(() => {
    const timer = setTimeout(() => {
      if (searchQuery.length >= 2) performSearch(searchQuery, searchExchange)
    }, 200)
    return () => clearTimeout(timer)
  }, [searchQuery, searchExchange, performSearch])

  // Symbol management
  const addSymbol = (symbol: string, exchange: string) => {
    const key = `${exchange}:${symbol}`
    if (activeSymbols.has(key)) {
      showToast.error('Already added')
      return
    }
    setActiveSymbols((prev) =>
      new Map(prev).set(key, { symbol, exchange, data: {}, subscriptions: new Set() })
    )
    setSearchQuery('')
    setShowSearchResults(false)
    logEvent(`Added: ${key}`, 'success')
  }

  const removeSymbol = (symbol: string, exchange: string) => {
    const key = `${exchange}:${symbol}`
    const existing = activeSymbols.get(key)
    existing?.subscriptions.forEach((mode) => unsubscribe(symbol, exchange, mode))
    setActiveSymbols((prev) => {
      const updated = new Map(prev)
      updated.delete(key)
      return updated
    })
    logEvent(`Removed: ${key}`, 'info')
  }

  const clearAllSymbols = () => {
    unsubscribeAll()
    setActiveSymbols(new Map())
    logEvent('Cleared all symbols', 'info')
  }

  // Toggle helpers
  const toggleDepth = (key: string) => {
    setExpandedDepths((prev) => {
      const newSet = new Set(prev)
      newSet.has(key) ? newSet.delete(key) : newSet.add(key)
      return newSet
    })
  }

  const toggleCard = (key: string) => {
    setExpandedCards((prev) => {
      const newSet = new Set(prev)
      newSet.has(key) ? newSet.delete(key) : newSet.add(key)
      return newSet
    })
  }

  // Click outside
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (searchInputRef.current && !searchInputRef.current.contains(e.target as Node)) {
        setShowSearchResults(false)
      }
    }
    document.addEventListener('click', handler)
    return () => document.removeEventListener('click', handler)
  }, [])

  // Auto-scroll logs when new entries arrive
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentionally triggers on logs/rawMessages changes
  useEffect(() => {
    if (logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight
    }
  }, [logs, rawMessages])

  // Load/save symbols
  useEffect(() => {
    const saved = localStorage.getItem('ws_test_symbols')
    if (saved) {
      try {
        const symbols = JSON.parse(saved)
        const newMap = new Map<string, SymbolData>()
        symbols.forEach((key: string) => {
          const [exchange, symbol] = key.split(':')
          newMap.set(key, { symbol, exchange, data: {}, subscriptions: new Set() })
        })
        setActiveSymbols(newMap)
      } catch (_err) {}
    }
  }, [])

  useEffect(() => {
    localStorage.setItem('ws_test_symbols', JSON.stringify(Array.from(activeSymbols.keys())))
  }, [activeSymbols])

  const subscribedCount = Array.from(activeSymbols.values()).filter(
    (s) => s.subscriptions.size > 0
  ).length

  // Market Data Cards
  const cardsPart = (
    <div
      key="cards"
      className={cn(
        'grid content-start bg-surface md:[grid-area:cards] xl:min-h-0 xl:grid-cols-2 xl:overflow-y-auto',
        '[&>*]:border-b [&>*]:border-line xl:[&>*:nth-child(odd)]:border-r',
        '[&>*]:[--tw-border-style:var(--rule-style)]'
      )}
    >
      {Array.from(activeSymbols.entries()).map(([key, symbolData]) => (
        <QuoteCard
          key={key}
          label={key}
          data={symbolData.data}
          subscriptions={symbolData.subscriptions}
          lastUpdate={symbolData.lastUpdate}
          depthLevel={depthLevel}
          expanded={expandedCards.has(key)}
          depthExpanded={expandedDepths.has(key)}
          onToggleCard={() => toggleCard(key)}
          onToggleDepth={() => toggleDepth(key)}
          onModeClick={(mode) =>
            symbolData.subscriptions.has(mode)
              ? unsubscribe(symbolData.symbol, symbolData.exchange, mode)
              : subscribe(symbolData.symbol, symbolData.exchange, mode)
          }
          formatCurrency={formatCurrency}
        />
      ))}
    </div>
  )

  // Order Updates (account-level stream)
  const ordersPart = (
    <OrderUpdatesPanel
      key="orders"
      updates={orderUpdates}
      getKey={(u) => u.id}
      subscribed={ordersSubscribed}
      isAuthenticated={isAuthenticated}
      onToggle={toggleOrderUpdates}
      onClear={() => setOrderUpdates([])}
      idleText="Subscribe, then order status changes (from the broker feed or analyzer mode) appear here in real time."
      formatPrice={formatPrice}
      className={cn('border-t border-line md:[grid-area:orders]', RULE)}
    />
  )

  // Event Log
  const consolePart = (
    <ConsolePanel
      key="console"
      count={showRawLogs ? rawMessages.length : logs.length}
      actions={
        <Button
          variant="ghost"
          size="xs"
          onClick={() => setShowRawLogs(!showRawLogs)}
          className={cn(
            'max-md:h-11 max-md:px-3 max-md:text-sm',
            showRawLogs && 'bg-raised text-foreground'
          )}
        >
          {showRawLogs ? 'Parsed' : 'Raw'}
        </Button>
      }
      onClear={() => {
        setLogs([])
        setRawMessages([])
      }}
      scrollRef={logContainerRef}
      className={cn(
        'relative border-t border-line md:min-h-[260px] md:border-r md:[grid-area:console]',
        RULE
      )}
      bodyClassName="h-56 md:absolute md:inset-x-0 md:top-9 md:bottom-0 md:h-auto"
    >
      {showRawLogs ? (
        rawMessages.length === 0 ? (
          <ConsoleEmpty>No raw messages...</ConsoleEmpty>
        ) : (
          rawMessages.map((msg) => (
            <div key={msg.id} className="break-all text-text-2">
              {msg.text}
            </div>
          ))
        )
      ) : logs.length === 0 ? (
        <ConsoleEmpty>Waiting for events...</ConsoleEmpty>
      ) : (
        logs.map((log) => (
          <ConsoleLine
            key={log.id}
            timestamp={log.timestamp}
            message={log.message}
            type={log.type}
          />
        ))
      )}
    </ConsolePanel>
  )

  return (
    <div data-page-flush className={cn('flex flex-col', BODY_HEIGHT)}>
      <h1 className="sr-only">WebSocket Console</h1>
      <StreamBand
        tag={depthLevel > 5 ? `DEPTH ${depthLevel}` : 'TEST'}
        description={
          depthLevel > 5
            ? `${depthLevel}-level market depth testing (broker dependent)`
            : 'Real-time market data testing interface (independent connection)'
        }
        autoReconnect={autoReconnect}
        onAutoReconnectChange={setAutoReconnect}
        isConnected={isConnected}
        isConnecting={isConnecting}
        isAuthenticated={isAuthenticated}
        onConnect={connectWebSocket}
        onDisconnect={disconnectWebSocket}
      />

      <div className={BODY_GRID}>
        <div className={cn('border-line md:border-r md:[grid-area:controls]', RULE)}>
          <StatStrip cells={3}>
            <StatCell
              label="Messages"
              value={messageCount}
              caption={
                lastMessageTime
                  ? `${((Date.now() - lastMessageTime) / 1000).toFixed(1)}s ago`
                  : '--'
              }
            />
            <StatCell
              label="Symbols"
              value={activeSymbols.size}
              caption={`${subscribedCount} subscribed`}
            />
            <StatCell
              label="Status"
              value={isAuthenticated ? 'Ready' : isConnected ? 'Pending' : 'Offline'}
              mono={false}
            />
          </StatStrip>
          <SymbolsPanel
            searchRef={searchInputRef}
            searchQuery={searchQuery}
            onSearchQueryChange={setSearchQuery}
            onSearchFocus={() => searchQuery.length >= 2 && setShowSearchResults(true)}
            isSearching={isSearching}
            showResults={showSearchResults}
            results={searchResults}
            onPick={addSymbol}
            searchExchange={searchExchange}
            onSearchExchangeChange={setSearchExchange}
            exchanges={tradingExchanges}
            symbols={Array.from(activeSymbols.entries())}
            onRemove={removeSymbol}
            isConnected={isConnected}
            depthLevel={depthLevel}
            onSubscribeAll={subscribeAll}
            onUnsubscribeAll={unsubscribeAll}
            onClearAll={clearAllSymbols}
          />
        </div>

        {wide ? [cardsPart, consolePart, ordersPart] : [cardsPart, ordersPart, consolePart]}
      </div>
    </div>
  )
}

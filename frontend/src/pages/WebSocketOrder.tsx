import { Radio } from 'lucide-react'
import { useCallback, useEffect, useInsertionEffect, useMemo, useRef, useState } from 'react'
import { fetchCSRFToken } from '@/api/client'
import { OrderUpdatesPanel } from '@/components/developer/OrderUpdatesPanel'
import {
  ConsoleEmpty,
  ConsoleLine,
  ConsolePanel,
  StatCell,
  StatStrip,
  StreamBand,
} from '@/components/developer/StreamParts'
import { formatPrice } from '@/components/developer/streamFormat'
import { RULE } from '@/components/developer/streamStyles'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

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
  /** Numbered as it arrives, so the row keeps its key as newer ones push in. */
  seq: number
}

interface LogEntry {
  /** Numbered as it is written, so the line keeps its key as old ones drop off. */
  seq: number
  timestamp: string
  message: string
  type: 'info' | 'success' | 'error' | 'data' | 'warn'
}

/**
 * From 1024 the page fills the body between the top bar and the status
 * strip: Order Updates takes the height that is left and scrolls inside,
 * with the console at the foot. Below that the page scrolls.
 */
function bodyHeight(nav: string): string {
  return nav === 'top' ? 'lg:h-[calc(100dvh-117px)]' : 'lg:h-[calc(100dvh-76px)]'
}

export default function WebSocketOrder() {
  const nav = useThemeStore((s) => s.nav)
  // Connection state - INDEPENDENT WebSocket (dedicated order-update stream)
  const [isConnected, setIsConnected] = useState(false)
  const [isConnecting, setIsConnecting] = useState(false)
  const [isAuthenticated, setIsAuthenticated] = useState(false)
  const [autoReconnect, setAutoReconnect] = useState(true)
  // Mirror autoReconnect into a ref so the long-lived socket.onclose handler
  // reads the CURRENT toggle value, not the one captured when the socket opened.
  const autoReconnectRef = useRef(autoReconnect)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    autoReconnectRef.current = autoReconnect
  })
  const socketRef = useRef<WebSocket | null>(null)
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // False once the page has gone, so a connect still waiting on its config
  // request does not open a socket that nothing would ever close.
  const mountedRef = useRef(false)

  // Metrics
  const [messageCount, setMessageCount] = useState(0)
  const [lastMessageTime, setLastMessageTime] = useState<number | null>(null)

  // Order updates (account-level stream, no symbols)
  const [ordersSubscribed, setOrdersSubscribed] = useState(false)
  const [orderUpdates, setOrderUpdates] = useState<OrderUpdate[]>([])

  // UI state
  const [logs, setLogs] = useState<LogEntry[]>([])
  const logContainerRef = useRef<HTMLDivElement>(null)

  // Numbers every log line and order update as it is made.
  const entrySeq = useRef(0)

  // Logging
  const logEvent = useCallback((message: string, type: LogEntry['type'] = 'info') => {
    const timestamp = new Date().toLocaleTimeString('en-IN', { hour12: false })
    const seq = ++entrySeq.current
    setLogs((prev) => [...prev.slice(-199), { seq, timestamp, message, type }])
  }, [])

  // CSRF token
  const getCsrfToken = useCallback(async () => fetchCSRFToken(), [])

  const sendSubscribeOrders = useCallback(() => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) return
    socketRef.current.send(JSON.stringify({ action: 'subscribe_orders' }))
    logEvent('Subscribing order updates...', 'info')
  }, [logEvent])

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
            seq: ++entrySeq.current,
          }
          setOrderUpdates((prev) => [update, ...prev].slice(0, 200))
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

  // WebSocket connection
  const connectWebSocket = useCallback(async () => {
    // Treat an in-flight handshake (CONNECTING) as active too, so rapid retries
    // don't spawn duplicate sockets and duplicate config/auth requests.
    const readyState = socketRef.current?.readyState
    if (readyState === WebSocket.OPEN || readyState === WebSocket.CONNECTING) {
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
        setIsConnected(false)
        setIsConnecting(false)
        setIsAuthenticated(false)
        setOrdersSubscribed(false)
        logEvent(`Disconnected (code: ${event.code})`, event.wasClean ? 'info' : 'error')

        if (mountedRef.current && autoReconnectRef.current && !event.wasClean) {
          logEvent('Auto-reconnect in 3s...', 'warn')
          reconnectTimeoutRef.current = setTimeout(connectWebSocket, 3000)
        }
      }

      socket.onerror = () => {
        logEvent('Connection error', 'error')
        setIsConnecting(false)
      }

      socket.onmessage = (event) => {
        setMessageCount((c) => c + 1)
        setLastMessageTime(Date.now())
        try {
          const data = JSON.parse(event.data)
          handleMessage(data)
        } catch {
          logEvent('Parse error', 'error')
        }
      }
    } catch (err) {
      logEvent(`Connection failed: ${err}`, 'error')
      setIsConnecting(false)
    }
  }, [getCsrfToken, handleMessage, logEvent])

  const disconnectWebSocket = () => {
    if (reconnectTimeoutRef.current) {
      clearTimeout(reconnectTimeoutRef.current)
      reconnectTimeoutRef.current = null
    }
    if (socketRef.current) {
      socketRef.current.close(1000, 'User disconnect')
      socketRef.current = null
    }
    setIsConnected(false)
    setIsAuthenticated(false)
    setOrdersSubscribed(false)
    logEvent('Disconnected by user', 'info')
  }

  // Order-update stream toggle (account-level, no symbols)
  const toggleOrderUpdates = () => {
    if (!socketRef.current || socketRef.current.readyState !== WebSocket.OPEN) {
      showToast.error('Not connected')
      return
    }
    if (ordersSubscribed) {
      socketRef.current.send(JSON.stringify({ action: 'unsubscribe_orders' }))
      logEvent('Unsubscribing order updates...', 'info')
    } else {
      sendSubscribeOrders()
    }
  }

  // Auto-scroll logs when new entries arrive
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentionally triggers on logs changes
  useEffect(() => {
    if (logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight
    }
  }, [logs])

  // Clean up socket on unmount
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (reconnectTimeoutRef.current) clearTimeout(reconnectTimeoutRef.current)
      if (socketRef.current) {
        socketRef.current.close(1000, 'Page unmount')
        socketRef.current = null
      }
    }
  }, [])

  // Computed values
  const filledCount = useMemo(
    () => orderUpdates.filter((u) => u.order_status === 'complete').length,
    [orderUpdates]
  )
  const rejectedCount = useMemo(
    () => orderUpdates.filter((u) => u.order_status === 'rejected').length,
    [orderUpdates]
  )

  return (
    <div data-page-flush className={cn('flex flex-col', bodyHeight(nav))}>
      <h1 className="sr-only">Order Stream</h1>
      <StreamBand
        tag="WS"
        description="Real-time order status stream over WebSocket (independent connection)"
        autoReconnect={autoReconnect}
        onAutoReconnectChange={setAutoReconnect}
        isConnected={isConnected}
        isConnecting={isConnecting}
        isAuthenticated={isAuthenticated}
        onConnect={connectWebSocket}
        onDisconnect={disconnectWebSocket}
      />

      <StatStrip cells={4}>
        <StatCell
          label="Messages"
          value={messageCount}
          caption={
            lastMessageTime ? `${((Date.now() - lastMessageTime) / 1000).toFixed(1)}s ago` : '--'
          }
          captionInline
        />
        <StatCell label="Orders" value={orderUpdates.length} />
        <StatCell label="Filled" value={filledCount} dot={filledCount > 0 ? 'done' : undefined} />
        <StatCell
          label="Rejected"
          value={rejectedCount}
          dot={rejectedCount > 0 ? 'failed' : undefined}
        />
      </StatStrip>

      {/* Order Updates (account-level stream) */}
      <OrderUpdatesPanel
        updates={orderUpdates}
        getKey={(u) => u.seq}
        subscribed={ordersSubscribed}
        isAuthenticated={isAuthenticated}
        onToggle={toggleOrderUpdates}
        onClear={() => setOrderUpdates([])}
        idleText="Connect and subscribe, then order status changes (from the broker feed or analyzer mode) appear here in real time."
        emptyIcon={Radio}
        formatPrice={formatPrice}
        className="min-h-[320px] flex-1"
      />

      {/* Event Log */}
      <ConsolePanel
        count={logs.length}
        onClear={() => setLogs([])}
        scrollRef={logContainerRef}
        className={cn('shrink-0 border-t border-line', RULE)}
        bodyClassName="h-56"
      >
        {logs.length === 0 ? (
          <ConsoleEmpty>Waiting for events...</ConsoleEmpty>
        ) : (
          logs.map((log) => (
            <ConsoleLine
              key={log.seq}
              timestamp={log.timestamp}
              message={log.message}
              type={log.type}
            />
          ))
        )}
      </ConsolePanel>
    </div>
  )
}

import { Clock, Globe, Plug, Unplug, Zap } from 'lucide-react'
import { SWITCH_TOUCH } from '@/components/developer/streamStyles'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'

interface ConnectionPanelProps {
  isConnected: boolean
  isConnecting: boolean
  isAuthenticated: boolean
  wsUrl: string | null
  lastLatency: number | null
  averageLatency: number | null
  autoReconnect: boolean
  onConnect: () => void
  onDisconnect: () => void
  onAutoReconnectChange: (value: boolean) => void
  onPing: () => void
}

export function ConnectionPanel({
  isConnected,
  isConnecting,
  isAuthenticated,
  wsUrl,
  lastLatency,
  averageLatency,
  autoReconnect,
  onConnect,
  onDisconnect,
  onAutoReconnectChange,
  onPing,
}: ConnectionPanelProps) {
  // The connection as a status pill: the dot carries the tone and does not pulse.
  const getStatusBadge = () => {
    if (isConnecting) {
      return (
        <Badge variant="status-working" className="rounded-full bg-raised px-2 py-0.5">
          Connecting...
        </Badge>
      )
    }

    if (isAuthenticated) {
      return (
        <Badge variant="status-done" className="rounded-full bg-raised px-2 py-0.5">
          Authenticated
        </Badge>
      )
    }

    if (isConnected) {
      return (
        <Badge variant="status-working" className="rounded-full bg-raised px-2 py-0.5">
          Connected
        </Badge>
      )
    }

    return (
      <Badge variant="status-off" className="rounded-full bg-raised px-2 py-0.5">
        Disconnected
      </Badge>
    )
  }

  // A quick round trip reads in text colour; only a slow one takes a tone.
  const getLatencyColor = (latency: number | null) => {
    if (!latency) return 'text-text-3'
    if (latency < 100) return 'text-foreground'
    if (latency < 300) return 'text-warning'
    return 'text-loss'
  }

  return (
    <div className="flex flex-col gap-2 border-b border-line px-4 py-3 [--tw-border-style:var(--rule-style)] max-xl:px-3">
      {/* Status and Controls */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">{getStatusBadge()}</div>
        <div className="flex items-center gap-2">
          {!isConnected && !isConnecting ? (
            <Button
              size="sm"
              className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
              onClick={onConnect}
            >
              <Plug />
              Connect
            </Button>
          ) : (
            // Disconnect ends the session, so it is a destructive action (decision 18).
            <Button
              size="sm"
              variant="danger-outline"
              className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
              onClick={onDisconnect}
              disabled={isConnecting}
            >
              <Unplug />
              Disconnect
            </Button>
          )}
          {isAuthenticated && (
            <Button
              size="sm"
              variant="outline"
              className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
              onClick={onPing}
              title="Send ping to measure latency"
            >
              <Zap />
              Ping
            </Button>
          )}
        </div>
      </div>

      {/* WebSocket URL */}
      {wsUrl && (
        <div className="flex items-center gap-2 text-xs">
          <Globe className="size-3.5 shrink-0 text-text-3" />
          <span className="truncate font-mono text-text-2">{wsUrl}</span>
        </div>
      )}

      {/* Latency Display */}
      {isAuthenticated && (lastLatency !== null || averageLatency !== null) && (
        <div className="flex items-center gap-4 text-xs">
          {lastLatency !== null && (
            <div className="flex items-center gap-1.5">
              <Clock className="size-3.5 text-text-3" />
              <span className="text-text-2">Last:</span>
              <span
                className={cn('font-mono font-medium tabular-nums', getLatencyColor(lastLatency))}
              >
                {lastLatency}ms
              </span>
            </div>
          )}
          {averageLatency !== null && (
            <div className="flex items-center gap-1.5">
              <span className="text-text-2">Avg:</span>
              <span
                className={cn(
                  'font-mono font-medium tabular-nums',
                  getLatencyColor(averageLatency)
                )}
              >
                {averageLatency}ms
              </span>
            </div>
          )}
        </div>
      )}

      {/* Auto-reconnect toggle */}
      <div className="flex items-center gap-2 pt-1 max-md:min-h-11">
        <Switch
          checked={autoReconnect}
          onCheckedChange={onAutoReconnectChange}
          disabled={isConnected}
          className={SWITCH_TOUCH}
        />
        <span className="text-sm text-foreground">Auto-reconnect</span>
      </div>
    </div>
  )
}

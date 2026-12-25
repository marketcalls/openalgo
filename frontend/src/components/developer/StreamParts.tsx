import { Link2, Link2Off, Trash2 } from 'lucide-react'
import type { ReactNode, RefObject } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { Switch } from '@/components/ui/switch'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { TABLET_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import {
  CONSOLE_TONE,
  type ConsoleTone,
  MICRO,
  PANEL_HEAD,
  PILL_PLATE,
  RULE,
  SWITCH_TOUCH,
} from './streamStyles'

/*
 * The parts the two stream consoles share: /websocket/test and
 * /websocket/order each open their own socket and keep their own state, and
 * draw it through these. Nothing here sends, subscribes or stores anything.
 */

interface ConnectionState {
  isConnected: boolean
  isConnecting: boolean
  isAuthenticated: boolean
}

/** The connection as a status pill: the dot carries the tone. */
export function ConnectionPill({
  isConnected,
  isAuthenticated,
  className,
}: Omit<ConnectionState, 'isConnecting'> & { className?: string }) {
  const tone = isAuthenticated ? 'status-done' : isConnected ? 'status-working' : 'status-off'
  return (
    <Badge variant={tone} className={cn(PILL_PLATE, className)}>
      {isAuthenticated ? 'Authenticated' : isConnected ? 'Connected' : 'Offline'}
    </Badge>
  )
}

interface StreamBandProps extends ConnectionState {
  tag: string
  description: string
  autoReconnect: boolean
  onAutoReconnectChange: (value: boolean) => void
  onConnect: () => void
  onDisconnect: () => void
}

/**
 * The connection band at the top of a stream page: the page tag, what the
 * page tests, Auto-reconnect, the connection and the one Connect or
 * Disconnect button. From 768 it is one 48 row; on a phone it is two rows
 * that stay under the app bar while the page scrolls, with the description
 * below them.
 */
export function StreamBand({
  tag,
  description,
  autoReconnect,
  onAutoReconnectChange,
  isConnected,
  isConnecting,
  isAuthenticated,
  onConnect,
  onDisconnect,
}: StreamBandProps) {
  // Where a phone draws the band's parts in another order than the desktop row,
  // they render in the order drawn at each width, so the keyboard and a screen
  // reader meet them as they are seen.
  const wide = useMediaQuery(TABLET_UP_QUERY)
  const tagPart = (
    <Badge key="tag" variant="secondary" className="font-mono">
      {tag}
    </Badge>
  )
  const descriptionPart = (
    <p key="description" className="hidden min-w-0 flex-1 truncate text-sm text-text-2 md:block">
      {description}
    </p>
  )
  const reconnectPart = (
    <div
      key="reconnect"
      className="flex shrink-0 items-center gap-2 text-sm text-foreground max-md:h-11 max-md:basis-full"
    >
      <Switch
        checked={autoReconnect}
        onCheckedChange={onAutoReconnectChange}
        className={SWITCH_TOUCH}
      />
      <span>Auto-reconnect</span>
    </div>
  )
  const pillPart = (
    <ConnectionPill key="pill" isConnected={isConnected} isAuthenticated={isAuthenticated} />
  )
  // Disconnect ends the stream, so it is a destructive action.
  const buttonPart = (
    <div key="button" className="shrink-0 max-md:ml-auto">
      {!isConnected ? (
        <Button
          onClick={onConnect}
          disabled={isConnecting}
          className="max-md:h-11 max-md:px-[15px]"
        >
          {isConnecting ? <Spinner /> : <Link2 />}
          {isConnecting ? 'Connecting' : 'Connect'}
        </Button>
      ) : (
        <Button
          onClick={onDisconnect}
          variant="danger-outline"
          className="max-md:h-11 max-md:px-[15px]"
        >
          <Link2Off />
          Disconnect
        </Button>
      )}
    </div>
  )
  return (
    <>
      <div
        className={cn(
          'flex flex-wrap items-center gap-x-3 border-b border-line bg-surface px-3 md:h-12 md:flex-nowrap md:px-4',
          RULE,
          // On a phone it stays pinned under the app bar and the Analyzer draft tape.
          'max-md:sticky max-md:top-[calc(3rem+var(--tape-h,0px))] max-md:z-20 max-md:pt-1'
        )}
      >
        {/* One row from 768; on a phone Auto-reconnect drops to a second row,
            so it comes after the button there. */}
        {wide
          ? [tagPart, descriptionPart, reconnectPart, pillPart, buttonPart]
          : [tagPart, descriptionPart, pillPart, buttonPart, reconnectPart]}
      </div>
      <p className="px-3 pt-2 pb-1 text-xs leading-4 text-text-2 md:hidden">{description}</p>
    </>
  )
}

/**
 * Counts in one strip on hairlines. Three cells sit in one row; four go two
 * by two on a phone.
 */
export function StatStrip({ cells, children }: { cells: 3 | 4; children: ReactNode }) {
  return (
    <div
      className={cn(
        'grid shrink-0 border-b border-line [&>*]:border-line [&>*]:[--tw-border-style:var(--rule-style)]',
        RULE,
        // The middle cell ("3 subscribed") keeps its caption on one line in
        // the 300 column; the other two share what is left.
        cells === 3
          ? 'grid-cols-[minmax(0,1fr)_minmax(max-content,1fr)_minmax(0,1fr)] [&>*:not(:last-child)]:border-r'
          : 'grid-cols-2 md:grid-cols-4 max-md:[&>*:nth-child(-n+2)]:border-b max-md:[&>*:nth-child(odd)]:border-r md:[&>*:not(:last-child)]:border-r'
      )}
    >
      {children}
    </div>
  )
}

interface StatCellProps {
  label: string
  value: ReactNode
  caption?: string
  /** The caption beside the value rather than under it. */
  captionInline?: boolean
  /** A small dot before the label: a fill seen, or a rejection seen. */
  dot?: 'done' | 'failed'
  /** Counts are mono; a status word is not. */
  mono?: boolean
}

export function StatCell({
  label,
  value,
  caption,
  captionInline = false,
  dot,
  mono = true,
}: StatCellProps) {
  const captionText = caption ? (
    <span className="font-mono text-xs leading-4 whitespace-nowrap text-text-3">{caption}</span>
  ) : null
  return (
    <div className="min-w-0 px-4 py-2 max-xl:px-3">
      <div className={cn(MICRO, 'flex items-center gap-1.5')}>
        {dot && (
          <span
            aria-hidden="true"
            className={cn('size-1.5 rounded-full', dot === 'done' ? 'bg-profit' : 'bg-loss')}
          />
        )}
        {label}
      </div>
      <div className="flex min-w-0 items-baseline gap-2">
        <span
          className={cn(
            'truncate text-lg leading-7 font-medium text-foreground',
            mono && 'font-mono tabular-nums'
          )}
        >
          {value}
        </span>
        {captionInline && captionText}
      </div>
      {!captionInline && captionText && <div className="leading-4">{captionText}</div>}
    </div>
  )
}

interface ConsolePanelProps {
  count: number
  /** Extra header actions before Clear, such as the Raw toggle. */
  actions?: ReactNode
  onClear: () => void
  scrollRef: RefObject<HTMLDivElement | null>
  className?: string
  bodyClassName?: string
  children: ReactNode
}

/** The page's own event log: newest line at the bottom, scrolling inside its body. */
export function ConsolePanel({
  count,
  actions,
  onClear,
  scrollRef,
  className,
  bodyClassName,
  children,
}: ConsolePanelProps) {
  return (
    <section className={cn('flex min-h-0 flex-col bg-surface', className)}>
      <div className={PANEL_HEAD}>
        <h2 className="text-sm leading-5 font-semibold text-foreground">Console</h2>
        <Badge variant="count">{count}</Badge>
        <div className="ml-auto flex items-center gap-1">
          {actions}
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={onClear}
            className="max-md:size-11 max-md:[&_svg:not([class*=size-])]:size-5"
          >
            <Trash2 />
          </Button>
        </div>
      </div>
      <div
        ref={scrollRef}
        className={cn(
          'overflow-y-auto px-4 py-3 font-mono text-xs leading-5 max-xl:px-3',
          bodyClassName
        )}
      >
        {children}
      </div>
    </section>
  )
}

export function ConsoleLine({
  timestamp,
  message,
  type,
}: {
  timestamp: string
  message: string
  type: ConsoleTone
}) {
  return (
    <div className={CONSOLE_TONE[type]}>
      <span className="text-text-3">[{timestamp}]</span> {message}
    </div>
  )
}

export function ConsoleEmpty({ children }: { children: ReactNode }) {
  return <div className="text-text-3">{children}</div>
}

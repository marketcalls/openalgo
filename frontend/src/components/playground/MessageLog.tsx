import { ChevronDown, ChevronRight, Download, Search, Trash2 } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import { cn } from '@/lib/utils'
import type { WebSocketMessage } from '@/types/websocket'

interface SyntaxToken {
  text: string
  type: 'key' | 'string' | 'number' | 'boolean' | 'null' | 'plain'
}

function tokenizeJson(json: string): SyntaxToken[] {
  // A very large message stays untokenised, in text colour: the 'plain' tone
  // is the punctuation's, quietest of all.
  if (json.length > 100 * 1024) {
    return [{ text: json, type: 'string' }]
  }

  const tokens: SyntaxToken[] = []
  const regex =
    /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)/g
  let lastIndex = 0
  let match = regex.exec(json)

  while (match !== null) {
    if (match.index > lastIndex) {
      tokens.push({ text: json.slice(lastIndex, match.index), type: 'plain' })
    }

    const text = match[0]
    let type: SyntaxToken['type'] = 'number'

    if (/^"/.test(text)) {
      type = /:$/.test(text) ? 'key' : 'string'
    } else if (/true|false/.test(text)) {
      type = 'boolean'
    } else if (/null/.test(text)) {
      type = 'null'
    }

    tokens.push({ text, type })
    lastIndex = regex.lastIndex
    match = regex.exec(json)
  }

  if (lastIndex < json.length) {
    tokens.push({ text: json.slice(lastIndex), type: 'plain' })
  }

  return tokens
}

// Monochrome JSON, as the request editor draws it: values in text colour,
// keys and literals one step quieter, punctuation quietest.
function getTokenClassName(type: SyntaxToken['type']): string {
  switch (type) {
    case 'key':
      return 'text-text-2'
    case 'string':
      return 'text-foreground'
    case 'number':
    case 'boolean':
    case 'null':
      return 'text-text-2'
    default:
      return 'text-text-3'
  }
}

function formatTimestamp(timestamp: number): string {
  const date = new Date(timestamp)
  const hours = String(date.getHours()).padStart(2, '0')
  const minutes = String(date.getMinutes()).padStart(2, '0')
  const seconds = String(date.getSeconds()).padStart(2, '0')
  const millis = String(date.getMilliseconds()).padStart(3, '0')
  return `${hours}:${minutes}:${seconds}.${millis}`
}

interface MessageLogProps {
  messages: WebSocketMessage[]
  onClear: () => void
  onExport: () => void
}

export function MessageLog({ messages, onClear, onExport }: MessageLogProps) {
  const [searchQuery, setSearchQuery] = useState('')
  const [expandedMessages, setExpandedMessages] = useState<Set<string>>(new Set())
  // Filter messages by search query
  const filteredMessages = useMemo(() => {
    if (!searchQuery.trim()) return messages

    const query = searchQuery.toLowerCase()
    return messages.filter((msg) => {
      const jsonStr = JSON.stringify(msg.data).toLowerCase()
      return jsonStr.includes(query)
    })
  }, [messages, searchQuery])

  const toggleExpanded = useCallback((id: string) => {
    setExpandedMessages((prev) => {
      const next = new Set(prev)
      if (next.has(id)) {
        next.delete(id)
      } else {
        next.add(id)
      }
      return next
    })
  }, [])

  const getDirectionBadge = (direction: WebSocketMessage['direction']) => {
    switch (direction) {
      case 'sent':
        return (
          <Badge variant="outline" className="shrink-0 font-mono">
            SENT
          </Badge>
        )
      case 'received':
        return (
          <Badge variant="secondary" className="shrink-0 font-mono">
            RECEIVED
          </Badge>
        )
      case 'error':
        return (
          <Badge variant="loss" className="shrink-0 font-mono">
            ERROR
          </Badge>
        )
      case 'system':
        return (
          <Badge variant="info" className="shrink-0 font-mono">
            SYSTEM
          </Badge>
        )
    }
  }

  const renderMessageContent = (msg: WebSocketMessage) => {
    const jsonStr = msg.rawData || JSON.stringify(msg.data, null, 2)
    const isExpanded = expandedMessages.has(msg.id)

    // Truncate for collapsed view
    const preview = jsonStr.length > 100 ? `${jsonStr.slice(0, 100)}...` : jsonStr

    return (
      <div className="relative min-w-0 pr-8">
        <div
          className={cn('cursor-pointer', !isExpanded && 'truncate')}
          onClick={() => toggleExpanded(msg.id)}
        >
          <span className="mr-2 font-mono text-xs text-text-3 tabular-nums">
            {formatTimestamp(msg.timestamp)}
          </span>
          {isExpanded ? (
            <pre className="mt-1 font-mono text-xs leading-5 break-words whitespace-pre-wrap">
              {tokenizeJson(jsonStr).map((token, i) => (
                <span key={i} className={getTokenClassName(token.type)}>
                  {token.text}
                </span>
              ))}
            </pre>
          ) : (
            <span className="font-mono text-xs text-foreground">{preview}</span>
          )}
        </div>
        {/* Expand/collapse button: always shown, since a touch screen has no hover to reveal it */}
        {jsonStr.length > 100 && (
          <button
            type="button"
            className="absolute -top-0.5 right-0 flex size-6 items-center justify-center rounded-sm text-text-2 outline-ring transition-colors hover:bg-pressed hover:text-foreground focus-visible:outline-2 max-md:-top-3 max-md:-right-2.5 max-md:size-11"
            onClick={() => toggleExpanded(msg.id)}
          >
            {isExpanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        )}
      </div>
    )
  }

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-surface">
      {/* Header */}
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-line px-4 [--tw-border-style:var(--rule-style)] max-xl:px-3 max-md:h-11">
        <div className="flex items-center gap-2">
          <span className="text-sm leading-5 font-semibold text-foreground">Message Log</span>
          <Badge variant="count">{filteredMessages.length}</Badge>
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon-xs"
            className="max-md:size-11"
            onClick={onClear}
            disabled={messages.length === 0}
            title="Clear messages"
            aria-label="Clear messages"
          >
            <Trash2 />
          </Button>
          <Button
            variant="ghost"
            size="icon-xs"
            className="max-md:size-11"
            onClick={onExport}
            disabled={messages.length === 0}
            title="Export messages"
            aria-label="Export messages"
          >
            <Download />
          </Button>
        </div>
      </div>

      {/* Search */}
      <div className="shrink-0 px-4 py-2 max-xl:px-3">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
          <Input
            placeholder="Filter messages..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="pl-8 max-md:h-11"
          />
        </div>
      </div>

      {/* Messages list. The empty state sits outside the scroll area, so it
          centres in the log rather than at its top. */}
      {filteredMessages.length === 0 ? (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-4 py-12 text-center">
          <div className="mb-3 text-4xl text-text-3">⋄</div>
          <p className="text-sm text-text-2">
            {searchQuery ? 'No messages match your search' : 'No messages yet'}
          </p>
          {!searchQuery && (
            <p className="mt-1 text-xs text-text-3">Send a message to see it here</p>
          )}
        </div>
      ) : (
        /* The viewport's inner box is a table by default, which lets a long line widen it; a block keeps each row to the panel so its preview truncates. */
        <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:block!">
          <div className="pb-2">
            {filteredMessages.map((msg) => (
              // A 20 line and 4 above and below: rows of 28 from 768, 44 on touch.
              <div
                key={msg.id}
                className="border-b border-grid px-4 py-1 transition-colors last:border-0 hover:bg-raised max-xl:px-3 max-md:py-3"
              >
                <div className="flex items-start gap-2 leading-5">
                  {getDirectionBadge(msg.direction)}
                  <div className="min-w-0 flex-1">{renderMessageContent(msg)}</div>
                </div>
              </div>
            ))}
          </div>
        </ScrollArea>
      )}
    </div>
  )
}

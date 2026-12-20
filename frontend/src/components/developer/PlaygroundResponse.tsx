import { Clock, Copy, Download, Send, Terminal } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

interface SyntaxToken {
  text: string
  /** 'unparsed' is a whole body left untokenised, drawn in text colour. */
  type: 'key' | 'string' | 'number' | 'boolean' | 'null' | 'plain' | 'unparsed'
}

function tokenizeJson(json: string): SyntaxToken[] {
  // Very large JSON is left untokenised, for performance.
  if (json.length > 100 * 1024) {
    return [{ text: json, type: 'unparsed' }]
  }

  const tokens: SyntaxToken[] = []
  const regex =
    /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)/g
  let lastIndex = 0
  let match = regex.exec(json)

  while (match !== null) {
    // Add plain text before this match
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

  // Add remaining plain text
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
    case 'unparsed':
      return 'text-foreground'
    case 'number':
    case 'boolean':
    case 'null':
      return 'text-text-2'
    default:
      return 'text-text-3'
  }
}

// The reply's status as a pill: the dot carries the tone and the words are in text colour.
function getStatusTone(status: number | null) {
  if (!status) return 'status-off' as const
  if (status >= 200 && status < 300) return 'status-done' as const
  if (status >= 400) return 'status-failed' as const
  return 'status-unknown' as const
}

const formatSize = (bytes: number) => {
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)}KB`
  return `${bytes}B`
}

interface PlaygroundResponseProps {
  isLoading: boolean
  responseStatus: number | null
  responseTime: number | null
  responseSize: number | null
  responseData: string | null
  responseHeaders: Record<string, string>
  onCopyCurl: () => void
  onCopyResponse: () => void
}

/** The response pane: the reply's status, time and size, its body with line numbers, and its headers. */
export function PlaygroundResponse({
  isLoading,
  responseStatus,
  responseTime,
  responseSize,
  responseData,
  responseHeaders,
  onCopyCurl,
  onCopyResponse,
}: PlaygroundResponseProps) {
  return (
    <div className="flex min-w-0 flex-1 flex-col max-md:min-h-[420px] max-md:flex-none">
      {/* Response Header */}
      <Tabs defaultValue="response" className="flex min-h-0 flex-1 flex-col gap-0">
        <div className="flex shrink-0 flex-wrap items-center justify-between border-b border-line bg-surface pr-2 [--tw-border-style:var(--rule-style)] xl:h-9 xl:flex-nowrap">
          <TabsList className="h-9 border-b-0 max-md:h-12">
            <TabsTrigger value="response" className="flex-none max-md:px-4 max-md:text-base">
              Response
            </TabsTrigger>
            <TabsTrigger value="headers" className="flex-none max-md:px-4 max-md:text-base">
              Headers
            </TabsTrigger>
          </TabsList>
          <div className="flex items-center gap-3 font-mono text-xs text-text-2 max-xl:order-last max-xl:h-9 max-xl:basis-full max-xl:border-t max-xl:border-line max-xl:px-3 max-xl:[--tw-border-style:var(--rule-style)] max-xl:empty:hidden xl:ml-auto">
            {responseStatus !== null && (
              <Badge
                variant={getStatusTone(responseStatus)}
                className="rounded-full bg-raised px-2 py-0.5 font-mono"
              >
                {responseStatus} {responseStatus >= 200 && responseStatus < 300 ? 'OK' : 'Error'}
              </Badge>
            )}
            {responseTime !== null && (
              <span className="flex items-center gap-1 tabular-nums">
                <Clock className="size-3.5 text-text-3" />
                {responseTime}ms
              </span>
            )}
            {responseSize !== null && (
              <span className="flex items-center gap-1 tabular-nums">
                <Download className="size-3.5 text-text-3" />
                {formatSize(responseSize)}
              </span>
            )}
          </div>
          <div className="ml-auto flex items-center gap-1 pl-3 xl:ml-0">
            <Button
              variant="ghost"
              size="xs"
              className="max-md:h-11 max-md:px-3 max-md:text-base"
              onClick={onCopyCurl}
            >
              <Terminal />
              cURL
            </Button>
            {responseData && (
              <Button
                variant="ghost"
                size="icon-xs"
                className="max-md:size-11"
                onClick={onCopyResponse}
                aria-label="Copy response"
              >
                <Copy />
              </Button>
            )}
          </div>
        </div>

        <TabsContent value="response" className="m-0 flex-1 overflow-hidden">
          <div className="flex h-full bg-surface">
            {responseData ? (
              <>
                {/* Line Numbers */}
                <div className="w-10 shrink-0 overflow-hidden border-r border-line bg-raised px-2 py-3 text-right font-mono text-xs text-text-3 select-none">
                  {responseData.split('\n').map((_, i) => (
                    <div key={i} className="leading-5">
                      {i + 1}
                    </div>
                  ))}
                </div>
                {/* Response Content */}
                <ScrollArea className="flex-1 p-3">
                  <pre className="font-mono text-xs leading-5 break-words whitespace-pre-wrap">
                    {tokenizeJson(responseData).map((token, i) => (
                      <span key={i} className={getTokenClassName(token.type)}>
                        {token.text}
                      </span>
                    ))}
                  </pre>
                </ScrollArea>
              </>
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center px-4 py-10 text-center">
                {isLoading ? (
                  <Spinner size={24} className="text-text-3" />
                ) : (
                  <>
                    <Send className="mb-3 size-5 text-text-3" />
                    <p className="text-sm text-text-2">No response yet</p>
                    <p className="mt-1 text-xs text-text-3">Click Send to make a request</p>
                  </>
                )}
              </div>
            )}
          </div>
        </TabsContent>

        <TabsContent value="headers" className="m-0 flex-1 overflow-auto bg-surface p-4">
          {Object.keys(responseHeaders).length > 0 ? (
            <div className="space-y-2 font-mono text-xs">
              {Object.entries(responseHeaders).map(([key, value]) => (
                <div key={key} className="flex gap-2">
                  <span className="text-text-2">{key}:</span>
                  <span className="break-all text-foreground">{value}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-xs text-text-3">No headers to display</div>
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}

import { FileText, Send } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { JsonEditor } from '@/components/ui/json-editor'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { cn } from '@/lib/utils'
import type { MessageTemplate } from '@/types/websocket'

// Extended template type with category
interface CategorizedTemplate extends MessageTemplate {
  category: 'auth' | 'subscribe' | 'depth' | 'orders' | 'unsubscribe' | 'broker'
}

// Message templates organized by category
function getMessageTemplates(isCrypto: boolean): CategorizedTemplate[] {
  const sym = isCrypto ? 'BTCUSDFUT' : 'RELIANCE'
  const exch = isCrypto ? 'CRYPTO' : 'NSE'
  const multiSymbols = isCrypto
    ? [
        { symbol: 'BTCUSDFUT', exchange: 'CRYPTO' },
        { symbol: 'ETHUSDFUT', exchange: 'CRYPTO' },
        { symbol: 'SOLUSDFUT', exchange: 'CRYPTO' },
      ]
    : [
        { symbol: 'RELIANCE', exchange: 'NSE' },
        { symbol: 'TCS', exchange: 'NSE' },
        { symbol: 'INFY', exchange: 'NSE' },
      ]

  return [
    // Authentication
    {
      key: 'authenticate',
      label: 'Authenticate',
      description: 'Authenticate with API key',
      template: { action: 'authenticate', api_key: '{{API_KEY}}' },
      category: 'auth',
    },
    // Subscriptions
    {
      key: 'subscribe_ltp',
      label: 'Subscribe LTP',
      description: 'Last Traded Price (Mode 1)',
      template: {
        action: 'subscribe',
        symbol: sym,
        exchange: exch,
        mode: 1,
      },
      category: 'subscribe',
    },
    {
      key: 'subscribe_quote',
      label: 'Subscribe Quote',
      description: 'Full Quote data (Mode 2)',
      template: {
        action: 'subscribe',
        symbol: sym,
        exchange: exch,
        mode: 2,
      },
      category: 'subscribe',
    },
    {
      key: 'subscribe_multiple',
      label: 'Subscribe Multiple',
      description: 'Multiple symbols at once',
      template: {
        action: 'subscribe',
        symbols: multiSymbols,
        mode: 1,
      },
      category: 'subscribe',
    },
    // Depth Subscriptions (Mode 3)
    {
      key: 'subscribe_depth_5',
      label: 'Depth 5 Levels',
      description: 'Market Depth - 5 bid/ask levels',
      template: {
        action: 'subscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
        depth: 5,
      },
      category: 'depth',
    },
    {
      key: 'subscribe_depth_20',
      label: 'Depth 20 Levels',
      description: 'Market Depth - 20 bid/ask levels',
      template: {
        action: 'subscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
        depth: 20,
      },
      category: 'depth',
    },
    {
      key: 'subscribe_depth_30',
      label: 'Depth 30 Levels',
      description: 'Market Depth - 30 levels (broker dependent)',
      template: {
        action: 'subscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
        depth: 30,
      },
      category: 'depth',
    },
    {
      key: 'subscribe_depth_50',
      label: 'Depth 50 Levels',
      description: 'Full Depth - 50 levels (broker dependent)',
      template: {
        action: 'subscribe',
        symbol: `${sym}:50`,
        exchange: exch,
        mode: 3,
        depth: 50,
      },
      category: 'depth',
    },
    {
      key: 'subscribe_depth_200',
      label: 'Depth 200 Levels',
      description: 'Full Depth - 200 levels (Dhan Pro plan, NSE and NFO)',
      template: {
        action: 'subscribe',
        symbol: `${sym}:200`,
        exchange: exch,
        mode: 3,
        depth: 200,
      },
      category: 'depth',
    },
    // Order Updates (account-level, no symbols)
    {
      key: 'subscribe_orders',
      label: 'Subscribe Order Updates',
      description: 'Real-time order status stream (fills, rejections, cancels)',
      template: { action: 'subscribe_orders' },
      category: 'orders',
    },
    {
      key: 'unsubscribe_orders',
      label: 'Unsubscribe Order Updates',
      description: 'Stop the order status stream',
      template: { action: 'unsubscribe_orders' },
      category: 'orders',
    },
    // Unsubscribe
    {
      key: 'unsubscribe_ltp',
      label: 'Unsubscribe LTP',
      description: 'Unsubscribe from LTP (Mode 1)',
      template: {
        action: 'unsubscribe',
        symbol: sym,
        exchange: exch,
        mode: 1,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_quote',
      label: 'Unsubscribe Quote',
      description: 'Unsubscribe from Quote (Mode 2)',
      template: {
        action: 'unsubscribe',
        symbol: sym,
        exchange: exch,
        mode: 2,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_depth',
      label: 'Unsubscribe Depth',
      description: 'Unsubscribe from Depth (Mode 3)',
      template: {
        action: 'unsubscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_depth_20',
      label: 'Unsubscribe Depth 20',
      description: 'Unsubscribe from 20-level Depth (broker dependent)',
      template: {
        action: 'unsubscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
        depth: 20,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_depth_30',
      label: 'Unsubscribe Depth 30',
      description: 'Unsubscribe from 30-level Depth (broker dependent)',
      template: {
        action: 'unsubscribe',
        symbol: sym,
        exchange: exch,
        mode: 3,
        depth: 30,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_depth_50',
      label: 'Unsubscribe Depth 50',
      description: 'Unsubscribe from 50-level Depth (broker dependent)',
      template: {
        action: 'unsubscribe',
        symbol: `${sym}:50`,
        exchange: exch,
        mode: 3,
        depth: 50,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_depth_200',
      label: 'Unsubscribe Depth 200',
      description: 'Unsubscribe from 200-level Depth (Dhan Pro plan)',
      template: {
        action: 'unsubscribe',
        symbol: `${sym}:200`,
        exchange: exch,
        mode: 3,
        depth: 200,
      },
      category: 'unsubscribe',
    },
    {
      key: 'unsubscribe_all',
      label: 'Unsubscribe All',
      description: 'Unsubscribe from all symbols',
      template: { action: 'unsubscribe_all' },
      category: 'unsubscribe',
    },
    // Broker Info
    {
      key: 'get_broker_info',
      label: 'Get Broker Info',
      description: 'Current broker information',
      template: { action: 'get_broker_info' },
      category: 'broker',
    },
    {
      key: 'get_supported_brokers',
      label: 'Get Supported Brokers',
      description: 'List all supported brokers',
      template: { action: 'get_supported_brokers' },
      category: 'broker',
    },
    {
      key: 'ping',
      label: 'Ping',
      description: 'Test connection latency',
      template: { action: 'ping', timestamp: '{{TIMESTAMP}}' },
      category: 'broker',
    },
  ]
}

// Category labels for display
const CATEGORY_LABELS: Record<CategorizedTemplate['category'], string> = {
  auth: 'Authentication',
  subscribe: 'Subscriptions',
  depth: 'Market Depth',
  orders: 'Order Updates',
  unsubscribe: 'Unsubscribe',
  broker: 'Broker Info',
}

// Get templates grouped by category
const getTemplatesByCategory = (isCrypto: boolean) => {
  const grouped: Record<string, CategorizedTemplate[]> = {}
  for (const template of getMessageTemplates(isCrypto)) {
    if (!grouped[template.category]) {
      grouped[template.category] = []
    }
    grouped[template.category].push(template)
  }
  return grouped
}

interface MessageComposerProps {
  value: string
  onChange: (value: string) => void
  onSend: (message: string) => void
  disabled?: boolean
  apiKey?: string
}

export function MessageComposer({
  value,
  onChange,
  onSend,
  disabled = false,
  apiKey = '',
}: MessageComposerProps) {
  const { isCrypto } = useSupportedExchanges()
  const [selectedTemplate, setSelectedTemplate] = useState<string | null>(null)
  const editorRef = useRef<{ focus: () => void } | null>(null)

  // Apply template
  const applyTemplate = useCallback(
    (templateKey: string) => {
      const template = getMessageTemplates(isCrypto).find(
        (t: CategorizedTemplate) => t.key === templateKey
      )
      if (!template) return

      let templateStr = JSON.stringify(template.template, null, 2)

      // Replace {{API_KEY}} placeholder with actual API key
      if (apiKey && templateStr.includes('{{API_KEY}}')) {
        templateStr = templateStr.replace('{{API_KEY}}', apiKey)
      }

      // Replace {{TIMESTAMP}} placeholder with current timestamp
      if (templateStr.includes('{{TIMESTAMP}}')) {
        templateStr = templateStr.replace('"{{TIMESTAMP}}"', String(Date.now()))
      }

      onChange(templateStr)
      setSelectedTemplate(templateKey)

      // Focus editor after applying template
      setTimeout(() => {
        editorRef.current?.focus()
      }, 100)
    },
    [onChange, apiKey, isCrypto]
  )

  const handleSend = useCallback(() => {
    if (!value.trim()) return
    onSend(value)
  }, [value, onSend])

  // Handle keyboard shortcuts
  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      // Ctrl+Enter or Cmd+Enter to send
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        if (disabled) return
        e.preventDefault()
        handleSend()
      }
    },
    [handleSend, disabled]
  )

  useEffect(() => {
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [handleKeyDown])

  return (
    <div className="flex h-full flex-col gap-3 px-4 py-3 max-xl:px-3">
      {/* Template selector */}
      <div className="flex shrink-0 items-center gap-2">
        <FileText className="size-4 shrink-0 text-text-3" />
        <Select
          value={selectedTemplate || ''}
          onValueChange={(value) => {
            if (value) {
              applyTemplate(value)
            }
          }}
          disabled={disabled}
        >
          <SelectTrigger className="min-w-0 flex-1 max-md:data-[size=default]:h-11">
            <SelectValue placeholder="Select a template..." />
          </SelectTrigger>
          <SelectContent>
            {Object.entries(getTemplatesByCategory(isCrypto)).map(([category, templates]) => (
              <SelectGroup key={category}>
                <SelectLabel className="text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]">
                  {CATEGORY_LABELS[category as CategorizedTemplate['category']]}
                </SelectLabel>
                {templates.map((template) => (
                  <SelectItem key={template.key} value={template.key}>
                    {template.label} - {template.description}
                  </SelectItem>
                ))}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
        {selectedTemplate && (
          <Button
            variant="ghost"
            size="sm"
            className="max-md:h-11 max-md:px-3 max-md:text-sm"
            onClick={() => {
              setSelectedTemplate(null)
              onChange('')
            }}
          >
            Clear
          </Button>
        )}
      </div>

      {/* JSON Editor */}
      <div className="min-h-0 flex-1 overflow-hidden rounded-md border border-line">
        <JsonEditor
          value={value}
          onChange={onChange}
          placeholder='{"action": "authenticate", "api_key": "..."}'
          className="h-full"
          readOnly={disabled}
        />
      </div>

      {/* Send button */}
      <div className="flex shrink-0 items-center justify-between gap-2">
        <span className="font-mono text-xs text-text-3">Ctrl+Enter to send</span>
        <Button
          size="sm"
          className={cn(
            'max-md:h-11 max-md:px-[15px] max-md:text-sm',
            disabled && 'cursor-not-allowed'
          )}
          onClick={handleSend}
          disabled={disabled || !value.trim()}
        >
          <Send />
          Send Message
        </Button>
      </div>
    </div>
  )
}

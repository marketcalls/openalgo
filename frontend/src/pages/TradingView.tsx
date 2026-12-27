import { ExternalLink, RefreshCw, Search } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { LocalhostWarning, PageBand, PageRoot, TABLET } from '@/components/platforms/parts'
import {
  BuilderLayout,
  CONTROL,
  ConfigPanel,
  GeneratedJsonPanel,
  NeedHelp,
  SEGMENT,
  TRIGGER,
  WebhookUrlPanel,
} from '@/components/platforms/WebhookBuilder'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface SearchResult {
  symbol: string
  name: string
  exchange: string
  token: string
}

// EXCHANGES and PRODUCTS are now dynamic — provided by useSupportedExchanges() hook

const PRODUCTS = [
  { value: 'MIS', label: 'MIS - Intraday' },
  { value: 'NRML', label: 'NRML - Carry Forward' },
  { value: 'CNC', label: 'CNC - Delivery' },
]

export default function TradingView() {
  const { tradingExchanges, defaultExchange, isCrypto } = useSupportedExchanges()

  // Form state
  const [alertMode, setAlertMode] = useState<'strategy' | 'line'>('strategy')
  const [symbol, setSymbol] = useState(isCrypto ? 'BTCUSDFUT' : 'NHPC')
  const [exchange, setExchange] = useState(defaultExchange)
  const [product, setProduct] = useState(isCrypto ? 'NRML' : 'MIS')
  const [action, setAction] = useState('BUY')
  const [quantity, setQuantity] = useState('1')

  // Search state
  const [searchResults, setSearchResults] = useState<SearchResult[]>([])
  const [showResults, setShowResults] = useState(false)
  const [isLoading, setIsLoading] = useState(false)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setExchange((prev) =>
      prev && tradingExchanges.some((ex) => ex.value === prev) ? prev : defaultExchange
    )
  }, [defaultExchange, tradingExchanges])

  // JSON output
  const [generatedJson, setGeneratedJson] = useState<string>('')

  // API key state
  const [apiKey, setApiKey] = useState<string>('')

  // Host config state for webhook URL
  const [hostConfig, setHostConfig] = useState<{
    host_server: string
    is_localhost: boolean
  } | null>(null)

  // Refs
  const inputWrapperRef = useRef<HTMLDivElement>(null)

  // Fetch host configuration and API key on mount
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no inputs, so no reply can be superseded, and a reply after unmount only sets state React ignores
  useEffect(() => {
    const fetchHostConfig = async () => {
      try {
        const response = await fetch('/api/config/host', { credentials: 'include' })
        // A refused reply has no host in it: the fallback below shows this
        // page's own address rather than a webhook URL built from the error.
        if (!response.ok) throw new Error('host configuration unavailable')
        const data = await response.json()
        setHostConfig(data)
      } catch (_error) {
        // Fallback to window.location.origin if config fetch fails
        setHostConfig({
          host_server: window.location.origin,
          is_localhost:
            window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1',
        })
      }
    }
    const fetchApiKey = async () => {
      try {
        const response = await fetch('/playground/api-key', { credentials: 'include' })
        if (response.ok) {
          const data = await response.json()
          setApiKey(data.api_key || '')
        }
      } catch {
        // Silently fail - API key may not exist yet
      }
    }
    fetchHostConfig()
    fetchApiKey()
  }, [])

  // Get webhook URL from host config or fallback to window.location.origin
  const endpoint = alertMode === 'strategy' ? '/api/v1/placesmartorder' : '/api/v1/placeorder'
  const webhookUrl = hostConfig
    ? `${hostConfig.host_server}${endpoint}`
    : `${window.location.origin}${endpoint}`

  // Debounced search
  const performSearch = useCallback(
    async (query: string) => {
      if (query.length < 2) {
        setSearchResults([])
        setShowResults(false)
        return
      }

      setIsLoading(true)
      try {
        const params = new URLSearchParams({ q: query })
        if (exchange) params.append('exchange', exchange)

        const response = await fetch(`/search/api/search?${params}`, {
          credentials: 'include',
        })
        const data = await readJsonReply(response)
        // A refused search shows no suggestions rather than a list built from
        // the error body.
        setSearchResults(data.status === 'error' ? [] : (data.results || []).slice(0, 10))
        setShowResults(true)
      } catch (_error) {
        setSearchResults([])
      } finally {
        setIsLoading(false)
      }
    },
    [exchange]
  )

  // Debounced input handler
  useEffect(() => {
    const timer = setTimeout(() => {
      if (symbol.length >= 2) {
        performSearch(symbol)
      }
    }, 300)
    return () => clearTimeout(timer)
    // react-doctor-disable-next-line react-doctor/prefer-use-effect-event -- performSearch changes only with the exchange, and a new exchange is meant to run the search again for the typed symbol
  }, [symbol, performSearch])

  // Click-outside handler
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (inputWrapperRef.current && !inputWrapperRef.current.contains(e.target as Node)) {
        setShowResults(false)
      }
    }
    document.addEventListener('click', handleClickOutside)
    return () => document.removeEventListener('click', handleClickOutside)
  }, [])

  const handleResultClick = (result: SearchResult) => {
    setSymbol(result.symbol)
    setExchange(result.exchange)
    setShowResults(false)
  }

  const generateJson = useCallback(
    (showError = true) => {
      if (!symbol || !exchange) {
        if (showError) {
          showToast.error('Please select a symbol and exchange', 'clipboard')
        }
        return
      }

      let json: Record<string, unknown>

      if (alertMode === 'strategy') {
        // Strategy Alert mode - uses {{strategy.order.action}} placeholder
        json = {
          apikey: apiKey || 'YOUR_API_KEY',
          strategy: 'TradingView Strategy',
          symbol: symbol,
          exchange: exchange,
          action: '{{strategy.order.action}}',
          product: product,
          pricetype: 'MARKET',
          quantity: '{{strategy.order.contracts}}',
          position_size: '{{strategy.position_size}}',
        }
      } else {
        // Line Alert mode - uses fixed action and quantity
        json = {
          apikey: apiKey || 'YOUR_API_KEY',
          strategy: 'TradingView Line Alert',
          symbol: symbol,
          exchange: exchange,
          action: action,
          product: product,
          pricetype: 'MARKET',
          quantity: quantity,
        }
      }

      setGeneratedJson(JSON.stringify(json, null, 2))
    },
    [symbol, exchange, apiKey, alertMode, product, action, quantity]
  )

  // Auto-generate JSON when values change
  useEffect(() => {
    generateJson(false)
  }, [generateJson])

  const copyToClipboard = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text)
      showToast.success(`${label} copied to clipboard`, 'clipboard')
    } catch {
      showToast.error('Copy failed - please copy manually', 'clipboard')
    }
  }

  return (
    <PageRoot fill>
      <PageBand
        title="TradingView Configuration"
        description="Generate webhook configuration for TradingView strategy alerts"
      />

      {/* Localhost Warning - only show if HOST_SERVER is not configured to external URL */}
      {hostConfig?.is_localhost && <LocalhostWarning platform="TradingView" />}

      <BuilderLayout
        webhook={
          <WebhookUrlPanel
            url={webhookUrl}
            description="Use this URL in your TradingView alerts"
            onCopy={() => copyToClipboard(webhookUrl, 'Webhook URL')}
          />
        }
        config={
          <ConfigPanel>
            {/* Mode Selector: a two-segment switch that assistive technology reads as tabs */}
            <Tabs value={alertMode} onValueChange={(v) => setAlertMode(v as 'strategy' | 'line')}>
              <TabsList className="grid h-9 w-full grid-cols-2 rounded-md border-0 bg-raised p-0.5 max-md:h-11">
                <TabsTrigger value="strategy" className={SEGMENT}>
                  Strategy Alert
                </TabsTrigger>
                <TabsTrigger value="line" className={SEGMENT}>
                  Line Alert
                </TabsTrigger>
              </TabsList>
            </Tabs>

            {/* Symbol Search */}
            <div className="space-y-2">
              <Label htmlFor="symbol">Symbol</Label>
              <div className="relative" ref={inputWrapperRef}>
                <span className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-text-3">
                  {isLoading ? <Spinner /> : <Search className="size-4" />}
                </span>
                <Input
                  id="symbol"
                  type="text"
                  placeholder="Search for symbol..."
                  value={symbol}
                  onChange={(e) => setSymbol(e.target.value)}
                  onFocus={() => {
                    if (symbol.length >= 2) setShowResults(true)
                  }}
                  autoComplete="off"
                  className={cn(CONTROL, 'pl-8 font-mono')}
                />

                {/* Autocomplete Results */}
                {showResults && searchResults.length > 0 && (
                  <div className="absolute z-50 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border border-line bg-overlay shadow-overlay">
                    {searchResults.map((result) => (
                      <div
                        key={`${result.exchange}:${result.symbol}:${result.token}`}
                        className="flex min-h-[52px] cursor-pointer items-center justify-between gap-3 border-b border-grid px-3 py-2 last:border-b-0 hover:bg-raised"
                        onClick={() => handleResultClick(result)}
                      >
                        <div className="min-w-0">
                          <div className="font-mono text-sm font-medium wrap-anywhere">
                            {result.symbol}
                          </div>
                          <div className="text-xs wrap-anywhere text-text-2">{result.name}</div>
                        </div>
                        <Badge variant="outline" className="font-mono">
                          {result.exchange}
                        </Badge>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Exchange */}
            <div className="space-y-2">
              <Label htmlFor="exchange">Exchange</Label>
              <Select value={exchange} onValueChange={setExchange}>
                <SelectTrigger className={cn(TRIGGER, 'font-mono')}>
                  <SelectValue placeholder="Select Exchange" />
                </SelectTrigger>
                <SelectContent className="font-mono">
                  {tradingExchanges.map((ex) => (
                    <SelectItem key={ex.value} value={ex.value}>
                      {ex.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Product Type (hidden for crypto — Delta Exchange ignores it) */}
            {!isCrypto && (
              <div className="space-y-2">
                <Label htmlFor="product">Product Type</Label>
                <Select value={product} onValueChange={setProduct}>
                  <SelectTrigger className={TRIGGER}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PRODUCTS.map((p) => (
                      <SelectItem key={p.value} value={p.value}>
                        {p.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}

            {/* Line Alert Mode Fields */}
            {alertMode === 'line' && (
              <>
                <div className="space-y-2">
                  <Label htmlFor="action">Action</Label>
                  <Select value={action} onValueChange={setAction}>
                    <SelectTrigger className={cn(TRIGGER, 'font-mono')}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent className="font-mono">
                      <SelectItem value="BUY">BUY</SelectItem>
                      <SelectItem value="SELL">SELL</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-2">
                  <Label htmlFor="quantity">Quantity</Label>
                  <Input
                    id="quantity"
                    type="number"
                    min="1"
                    value={quantity}
                    onChange={(e) => setQuantity(e.target.value)}
                    placeholder="Enter quantity"
                    className={cn(CONTROL, 'text-right font-mono')}
                  />
                </div>
              </>
            )}

            {/* Generate Button: the JSON already follows the form, so this only refreshes it */}
            <Button
              variant="secondary"
              onClick={() => generateJson()}
              className={cn(CONTROL, 'w-full')}
            >
              <RefreshCw />
              Generate JSON
            </Button>
          </ConfigPanel>
        }
        json={
          <GeneratedJsonPanel
            json={generatedJson}
            onCopy={() => copyToClipboard(generatedJson, 'JSON')}
          />
        }
        help={
          <NeedHelp>
            <p className="text-sm leading-5 text-text-2">
              Learn how to set up automated trading using TradingView webhooks with our step-by-step
              guide.
            </p>
            <Button asChild variant="outline" className={cn('max-md:h-11 max-md:w-full', TABLET)}>
              <a
                href="https://docs.openalgo.in/trading-platform/tradingview"
                target="_blank"
                rel="noopener noreferrer"
              >
                View Documentation
                <ExternalLink />
              </a>
            </Button>
          </NeedHelp>
        }
      />
    </PageRoot>
  )
}

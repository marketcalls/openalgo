import { Check, ChevronDown, CircleAlert, Ellipsis, RefreshCw, Wifi, WifiOff } from 'lucide-react'
import { type CSSProperties, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { oiProfileApi } from '@/api/oi-profile'
import {
  BarSettingsDropdown,
  ColumnConfigDropdown,
  ColumnReorderPanel,
  columnAlignClass,
  formatInLakhs,
  formatPrice,
  OptionChainRow,
  OptionChainSkeletonRow,
  type PlaceOrderParams,
  phoneColumns,
  ViewModeToggle,
  widestChainValue,
} from '@/components/option-chain'
import {
  TOOL_COMBOBOX,
  TOOL_COMBOBOX_VALUE,
  TOOL_PRIMARY,
  TOOL_SELECT,
  ToolControlBand,
} from '@/components/options-a/ToolControls'
import { ToolFigure, ToolFigureSkeleton, ToolFigureStrip } from '@/components/options-a/ToolFigures'
import { PlaceOrderDialog } from '@/components/trading'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Segmented } from '@/components/ui/segmented'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { Table, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useOptionChainLive } from '@/hooks/useOptionChainLive'
import { useOptionChainPreferences } from '@/hooks/useOptionChainPreferences'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { putCallRatio } from '@/lib/putCallRatio'
import { serverSentence } from '@/lib/serverSentence'
import { formatRatio } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import type { BarDataSource, BarStyle, OptionStrike } from '@/types/option-chain'
import { COLUMN_DEFINITIONS, isStrikeCount, MAX_STRIKE_COUNT } from '@/types/option-chain'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

const STRIKE_COUNTS = [5, 10, 15, 20, 25, 30, 40, 50, MAX_STRIKE_COUNT]

function StrikeCountPicker({
  count,
  onChange,
  className,
}: {
  count: number
  onChange: (count: number) => void
  className: string
}) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const hintId = useId()
  const custom = /^[0-9]+$/.test(draft) ? Number(draft) : NaN
  const valid = isStrikeCount(custom)

  function apply(value: number) {
    if (!isStrikeCount(value)) return
    onChange(value)
    setOpen(false)
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (next) setDraft('')
        setOpen(next)
      }}
    >
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          aria-label={`Strike count, ${count} per side`}
          className={cn('justify-between font-normal', className)}
        >
          {count} {count === 1 ? 'strike' : 'strikes'}
          <ChevronDown className="size-4 text-text-3" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        aria-label="Choose strike count"
        className="max-h-[var(--radix-popover-content-available-height)] overflow-y-auto"
      >
        <p className="mb-2 text-sm font-medium">Strikes on each side of ATM</p>
        <div className="grid grid-cols-3 gap-1.5">
          {STRIKE_COUNTS.map((value) => (
            <Button
              key={value}
              variant={value === count ? 'default' : 'outline'}
              aria-pressed={value === count}
              className="max-md:h-11"
              onClick={() => apply(value)}
            >
              {value}
            </Button>
          ))}
        </div>
        <form
          className="mt-3"
          onSubmit={(event) => {
            event.preventDefault()
            apply(custom)
          }}
        >
          <div className="flex gap-2">
            <Input
              aria-label="Custom strike count"
              inputMode="numeric"
              placeholder="Custom"
              className="max-md:h-11"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-invalid={!!draft && !valid}
              aria-describedby={hintId}
            />
            <Button type="submit" disabled={!valid} className="max-md:h-11">
              Apply
            </Button>
          </div>
          <p
            id={hintId}
            className={cn('mt-1.5 text-xs', draft && !valid ? 'text-loss' : 'text-text-2')}
          >
            Enter a whole number from 1 to {MAX_STRIKE_COUNT}.
          </p>
        </form>
      </PopoverContent>
    </Popover>
  )
}

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

function calculatePCR(chain: OptionStrike[]): number | null {
  let totalCeOi = 0
  let totalPeOi = 0

  chain.forEach((strike) => {
    if (strike.ce?.oi) totalCeOi += strike.ce.oi
    if (strike.pe?.oi) totalPeOi += strike.pe?.oi ?? 0
  })

  return putCallRatio(totalPeOi, totalCeOi)
}

function calculateTotals(chain: OptionStrike[]): {
  ceVolume: number
  peVolume: number
  ceOi: number
  peOi: number
} {
  let ceVolume = 0
  let peVolume = 0
  let ceOi = 0
  let peOi = 0

  chain.forEach((strike) => {
    if (strike.ce) {
      ceVolume += strike.ce.volume ?? 0
      ceOi += strike.ce.oi ?? 0
    }
    if (strike.pe) {
      peVolume += strike.pe.volume ?? 0
      peOi += strike.pe.oi ?? 0
    }
  })

  return { ceVolume, peVolume, ceOi, peOi }
}

/**
 * The rows drawn while the chain loads: as many strikes either side of the
 * ATM strike as the trader asked for, each placed against it.
 */
function skeletonStrikes(count: number): { offset: number; place: 'below' | 'atm' | 'above' }[] {
  return Array.from({ length: count * 2 + 1 }, (_, i) => {
    const offset = i - count
    return { offset, place: offset < 0 ? 'below' : offset === 0 ? 'atm' : 'above' }
  })
}

function getMaxValue(chain: OptionStrike[], dataSource: BarDataSource): number {
  let maxVal = 0
  chain.forEach((strike) => {
    const ceVal = dataSource === 'oi' ? strike.ce?.oi : strike.ce?.volume
    const peVal = dataSource === 'oi' ? strike.pe?.oi : strike.pe?.volume
    if (ceVal && ceVal > maxVal) maxVal = ceVal
    if (peVal && peVal > maxVal) maxVal = peVal
  })
  return maxVal || 1
}

export default function OptionChain() {
  const { apiKey } = useAuthStore()
  const {
    toolsFnoExchanges: fnoExchanges,
    defaultToolsFnoExchange: defaultFnoExchange,
    defaultUnderlyings,
  } = useSupportedExchanges()
  const {
    viewMode,
    visibleColumns,
    columnOrder,
    strikeCount,
    selectedUnderlying,
    barDataSource,
    barStyle,
    setViewMode,
    toggleColumn,
    reorderColumns,
    setStrikeCount,
    setSelectedUnderlying,
    setBarDataSource,
    setBarStyle,
    resetToDefaults,
  } = useOptionChainPreferences()

  const [selectedExchange, setSelectedExchange] = useState(defaultFnoExchange)
  const [underlyings, setUnderlyings] = useState<string[]>(
    defaultUnderlyings[defaultFnoExchange] || []
  )
  const [underlyingOpen, setUnderlyingOpen] = useState(false)
  const [selectedExpiry, setSelectedExpiry] = useState('')
  const [expiries, setExpiries] = useState<string[]>([])
  // Use ref for previous data to avoid causing re-renders and enable proper flash animation
  const previousDataRef = useRef<Map<number, OptionStrike>>(new Map())
  const [orderDialog, setOrderDialog] = useState<{
    open: boolean
    symbol: string
    exchange: string
    action: 'BUY' | 'SELL'
    quantity: number
    lotSize: number
    tickSize: number
  } | null>(null)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && fnoExchanges.some((ex) => ex.value === prev) ? prev : defaultFnoExchange
    )
  }, [defaultFnoExchange, fnoExchanges])

  const optionExchange = selectedExchange
  // Send NFO/BFO directly — backend resolves correct exchange for index vs stock
  const exchange = selectedExchange

  const {
    data,
    isConnected,
    isStreaming,
    isPaused,
    error,
    lastUpdate,
    refetch,
    isLoading,
    streamingSymbols,
  } = useOptionChainLive(
    apiKey,
    selectedUnderlying,
    exchange,
    optionExchange,
    convertExpiryForAPI(selectedExpiry),
    strikeCount,
    { enabled: !!selectedExpiry, oiRefreshInterval: 30000, pauseWhenHidden: true }
  )

  // Fetch underlyings when exchange changes. Keyed on this exchange's own
  // default list, so a list that arrives later refills the picker.
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await oiProfileApi.getUnderlyings(selectedExchange)
        if (cancelled) return
        if (response.status === 'success' && response.underlyings.length > 0) {
          setUnderlyings(response.underlyings)
          if (!response.underlyings.includes(defaults[0])) {
            setSelectedUnderlying(response.underlyings[0])
          }
        }
      } catch {
        // Keep defaults
      }
    }
    fetchUnderlyings()
    return () => {
      cancelled = true
    }
  }, [selectedExchange, exchangeDefaults, setSelectedUnderlying])

  // Fetch expiries when underlying changes
  useEffect(() => {
    if (!selectedUnderlying) return
    setExpiries([])
    setSelectedExpiry('')

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await oiProfileApi.getExpiries(selectedExchange, selectedUnderlying)
        if (cancelled) return
        if (response.status === 'success' && response.expiries.length > 0) {
          setExpiries(response.expiries)
          setSelectedExpiry(response.expiries[0])
        } else {
          setExpiries([])
          setSelectedExpiry('')
        }
      } catch (error) {
        if (cancelled) return
        showToast.error(serverSentence(error, 'Failed to load expiry dates'))
      }
    }
    fetchExpiries()
    return () => {
      cancelled = true
    }
  }, [selectedUnderlying, selectedExchange])

  // Update previous data ref after render (for flash animation)
  // Using useEffect to update AFTER the current data is rendered
  useEffect(() => {
    if (data?.chain) {
      // Schedule the ref update for after render so the current render uses old previous data
      const timeoutId = setTimeout(() => {
        const newMap = new Map<number, OptionStrike>()
        data.chain.forEach((strike) => {
          newMap.set(strike.strike, strike)
        })
        previousDataRef.current = newMap
      }, 100) // Short delay to allow flash animation to show
      return () => clearTimeout(timeoutId)
    }
  }, [data?.chain])

  // Keyboard shortcut: G flips Price <-> Greeks. Ignored while the user is
  // typing, so it does not hijack the underlying search box.
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== 'g' || e.ctrlKey || e.metaKey || e.altKey) return

      const target = e.target as HTMLElement | null
      if (target?.isContentEditable) return
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return

      e.preventDefault()
      setViewMode(viewMode === 'greeks' ? 'price' : 'greeks')
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [viewMode, setViewMode])

  const handleUnderlyingChange = (value: string) => {
    setSelectedUnderlying(value)
    setSelectedExpiry('')
    setExpiries([])
  }

  // Clear underlying / expiry / expiries in the SAME React event as the
  // exchange change, so the next render has expiry='' (which makes the
  // polling hook's enabled flag false) BEFORE useOptionChainPolling's
  // dependency-driven effect fires a fetch with the new exchange and the
  // previous exchange's underlying / expiry.
  const handleExchangeChange = (value: string) => {
    if (value === selectedExchange) return
    setSelectedExchange(value)
    setSelectedUnderlying('')
    setExpiries([])
    setSelectedExpiry('')
  }

  const handleRefresh = () => {
    refetch()
  }

  const handlePlaceOrder = useCallback((params: PlaceOrderParams) => {
    setOrderDialog({
      open: true,
      symbol: params.symbol,
      exchange: params.exchange,
      action: params.action,
      quantity: params.lotSize,
      lotSize: params.lotSize,
      tickSize: params.tickSize,
    })
  }, [])

  // Memoized callback for dialog close to prevent re-renders
  const handleOrderDialogClose = useCallback((open: boolean) => {
    if (!open) setOrderDialog(null)
  }, [])

  const pcr = useMemo(() => (data?.chain ? calculatePCR(data.chain) : null), [data?.chain])
  const totals = useMemo(
    () =>
      data?.chain ? calculateTotals(data.chain) : { ceVolume: 0, peVolume: 0, ceOi: 0, peOi: 0 },
    [data?.chain]
  )
  const maxBarValue = useMemo(
    () => (data?.chain ? getMaxValue(data.chain, barDataSource) : 1),
    [data?.chain, barDataSource]
  )

  // Get ordered visible columns for each side
  const visibleCeColumns = useMemo(() => {
    return columnOrder.filter((key) => {
      const col = COLUMN_DEFINITIONS.find((c) => c.key === key)
      return col?.side === 'ce' && visibleColumns.includes(key)
    })
  }, [columnOrder, visibleColumns])

  const visiblePeColumns = useMemo(() => {
    return columnOrder.filter((key) => {
      const col = COLUMN_DEFINITIONS.find((c) => c.key === key)
      return col?.side === 'pe' && visibleColumns.includes(key)
    })
  }, [columnOrder, visibleColumns])

  // On a phone the chain keeps two columns a side; the rest open under a tapped strike.
  const phoneCeColumns = useMemo(
    () => phoneColumns(visibleCeColumns, viewMode === 'greeks'),
    [visibleCeColumns, viewMode]
  )
  const phonePeColumns = useMemo(
    () => phoneColumns(visiblePeColumns, viewMode === 'greeks'),
    [visiblePeColumns, viewMode]
  )

  // A side's columns share its width evenly, so from the tablet up the table is
  // never narrower than every column needs for the widest value shown (or the
  // longest column word); past that it scrolls sideways in its container.
  const chainWidth = useMemo(() => {
    const perSide = Math.max(visibleCeColumns.length, visiblePeColumns.length)
    const widest = widestChainValue(data?.chain, visibleCeColumns, visiblePeColumns)
    return {
      '--chain-cols':
        visibleCeColumns.length > 0 && visiblePeColumns.length > 0 ? perSide * 2 : perSide,
      // Geist Mono at text-xs advances 0.45rem a character; 0.125rem spare for rounding.
      '--chain-value': `${widest * 0.45 + 0.125}rem`,
    } as CSSProperties
  }, [data?.chain, visibleCeColumns, visiblePeColumns])

  const settingLabel = 'text-text-3 text-xs leading-4 tracking-[0.06em] uppercase'

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">Option Chain</h1>
      <ToolControlBand
        selectors={
          <>
            <Select value={selectedExchange} onValueChange={handleExchangeChange}>
              <SelectTrigger className={cn('w-24', TOOL_SELECT)}>
                <SelectValue placeholder="Exchange" />
              </SelectTrigger>
              <SelectContent>
                {fnoExchanges.map((ex) => (
                  <SelectItem key={ex.value} value={ex.value}>
                    {ex.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Popover open={underlyingOpen} onOpenChange={setUnderlyingOpen}>
              <PopoverTrigger asChild>
                <Button
                  variant="outline"
                  role="combobox"
                  aria-expanded={underlyingOpen}
                  className={cn('w-38', TOOL_COMBOBOX)}
                >
                  <span className={TOOL_COMBOBOX_VALUE}>
                    {selectedUnderlying || 'Select Underlying'}
                  </span>
                  <ChevronDown className="text-text-3 size-4 shrink-0" />
                </Button>
              </PopoverTrigger>
              <PopoverContent className="w-48 p-0" align="start">
                <Command>
                  <CommandInput placeholder="Search underlying..." />
                  <CommandList>
                    <CommandEmpty>No underlying found</CommandEmpty>
                    <CommandGroup>
                      {underlyings.map((u) => (
                        <CommandItem
                          key={u}
                          value={u}
                          onSelect={() => {
                            handleUnderlyingChange(u)
                            setUnderlyingOpen(false)
                          }}
                        >
                          <Check
                            className={`mr-2 h-4 w-4 ${selectedUnderlying === u ? 'opacity-100' : 'opacity-0'}`}
                          />
                          {u}
                        </CommandItem>
                      ))}
                    </CommandGroup>
                  </CommandList>
                </Command>
              </PopoverContent>
            </Popover>
            <Select
              value={selectedExpiry}
              onValueChange={setSelectedExpiry}
              disabled={expiries.length === 0}
            >
              <SelectTrigger className={cn('w-36', TOOL_SELECT)}>
                <SelectValue placeholder="Select Expiry" />
              </SelectTrigger>
              <SelectContent>
                {expiries.map((exp) => (
                  <SelectItem key={exp} value={exp}>
                    {exp}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {/* On a phone the strike count moves into the chain settings sheet */}
            <StrikeCountPicker
              count={strikeCount}
              onChange={setStrikeCount}
              className="w-30 max-md:hidden"
            />
          </>
        }
        actions={
          <Button
            onClick={handleRefresh}
            disabled={!selectedExpiry || isLoading}
            className={TOOL_PRIMARY}
          >
            <RefreshCw className={cn('size-4', isLoading && 'animate-spin')} />
            Refresh
          </Button>
        }
      >
        {/* The chain's own switches: at the right beside Refresh from the tablet up */}
        <div className="flex items-center gap-2 md:flex-1 md:justify-end">
          <ViewModeToggle viewMode={viewMode} onViewModeChange={setViewMode} />
          <div className="flex items-center gap-0.5 max-md:hidden">
            <BarSettingsDropdown
              barDataSource={barDataSource}
              barStyle={barStyle}
              onBarDataSourceChange={setBarDataSource}
              onBarStyleChange={setBarStyle}
            />
            <ColumnConfigDropdown
              visibleColumns={visibleColumns}
              onToggleColumn={toggleColumn}
              onResetToDefaults={resetToDefaults}
            />
            <ColumnReorderPanel
              columnOrder={columnOrder}
              visibleColumns={visibleColumns}
              onReorderColumns={reorderColumns}
            />
          </div>
          {/* Phone: the strike count, bars and columns in one sheet */}
          <Sheet>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" className="text-text-2 size-11 md:hidden">
                <Ellipsis className="size-5" />
                <span className="sr-only">Chain settings</span>
              </Button>
            </SheetTrigger>
            <SheetContent
              side="bottom"
              aria-describedby={undefined}
              className="gap-0 pb-[env(safe-area-inset-bottom)]"
            >
              <SheetHeader className="sr-only">
                <SheetTitle>Chain settings</SheetTitle>
              </SheetHeader>
              <div className="flex flex-col gap-4 px-4 pt-6 pb-4">
                <div className="flex flex-col gap-2">
                  <span className={settingLabel}>Strike Count</span>
                  <StrikeCountPicker
                    count={strikeCount}
                    onChange={setStrikeCount}
                    className="h-11 w-full"
                  />
                </div>
                <div className="flex flex-col gap-2">
                  <span className={settingLabel}>Bar Data</span>
                  <Segmented
                    aria-label="Bar Data"
                    value={barDataSource}
                    onValueChange={(v) => setBarDataSource(v as BarDataSource)}
                    options={[
                      { value: 'oi', label: 'Open Interest' },
                      { value: 'volume', label: 'Volume' },
                    ]}
                    className="h-11 w-full [&>button]:flex-1 [&>button]:text-sm"
                  />
                </div>
                <div className="flex flex-col gap-2">
                  <span className={settingLabel}>Bar Style</span>
                  <Segmented
                    aria-label="Bar Style"
                    value={barStyle}
                    onValueChange={(v) => setBarStyle(v as BarStyle)}
                    options={[
                      { value: 'gradient', label: 'Gradient' },
                      { value: 'solid', label: 'Solid' },
                    ]}
                    className="h-11 w-full [&>button]:flex-1 [&>button]:text-sm"
                  />
                </div>
              </div>
              <div className="border-line flex flex-col border-t py-2 [--tw-border-style:var(--rule-style)]">
                <ColumnConfigDropdown
                  trigger="row"
                  visibleColumns={visibleColumns}
                  onToggleColumn={toggleColumn}
                  onResetToDefaults={resetToDefaults}
                />
                <ColumnReorderPanel
                  trigger="row"
                  columnOrder={columnOrder}
                  visibleColumns={visibleColumns}
                  onReorderColumns={reorderColumns}
                />
              </div>
            </SheetContent>
          </Sheet>
        </div>
      </ToolControlBand>

      {error ? (
        // The error takes the chain's place under the band, so the trader can
        // still change the underlying or expiry, or retry.
        <div className="flex flex-col items-center justify-center px-4 py-16 text-center md:py-24">
          <CircleAlert className="text-loss size-5" aria-hidden="true" />
          <h2 className="text-foreground mt-3 text-sm leading-5 font-semibold">
            Error Loading Option Chain
          </h2>
          <p className="text-text-2 mt-1 text-xs leading-4 [overflow-wrap:anywhere]">{error}</p>
          <Button variant="outline" onClick={handleRefresh} className="mt-4 max-md:h-11">
            <RefreshCw className="size-4" />
            Retry
          </Button>
        </div>
      ) : (
        <>
          {/* Until the first chain arrives its figures and rows are drawn as skeletons */}
          {data ? (
            <ToolFigureStrip>
              <ToolFigure
                size="lg"
                label={`${selectedUnderlying} Spot`}
                value={formatPrice(data.underlying_ltp)}
                caption={`Prev Close: ${formatPrice(data.underlying_prev_close)}`}
              />
              <ToolFigure
                size="lg"
                label="ATM Strike"
                value={data.atm_strike}
                caption={`Expiry: ${data.expiry_date}`}
              />
              <ToolFigure size="lg" label="PCR" value={formatRatio(pcr)} caption="Put/Call Ratio" />
              <ToolFigure
                size="lg"
                label="Total OI"
                value={
                  <>
                    <span className="text-profit">{formatInLakhs(totals.ceOi)}</span>
                    <span className="text-text-3 mx-2">|</span>
                    <span className="text-loss">{formatInLakhs(totals.peOi)}</span>
                  </>
                }
                caption={
                  <div className="flex items-center gap-3">
                    <div className="bg-raised h-1 flex-1 overflow-hidden rounded-full">
                      <div
                        className="bg-profit h-full transition-[width] duration-500 motion-reduce:transition-none"
                        style={{
                          width:
                            totals.ceOi + totals.peOi > 0
                              ? `${(totals.ceOi / (totals.ceOi + totals.peOi)) * 100}%`
                              : '0%',
                        }}
                      />
                    </div>
                    <span>PCR: {formatRatio(pcr)}</span>
                  </div>
                }
              />
            </ToolFigureStrip>
          ) : (
            <ToolFigureStrip>
              <ToolFigureSkeleton size="lg" caption />
              <ToolFigureSkeleton size="lg" caption />
              <ToolFigureSkeleton size="lg" caption />
              <ToolFigureSkeleton size="lg" caption />
            </ToolFigureStrip>
          )}

          {/* The chain scrolls under its own header from the tablet up */}
          <div className="md:[&_[data-slot=table-container]]:max-h-[calc(100dvh-var(--frame-h)-10.75rem)]">
            <Table
              className="w-full table-fixed md:min-w-[calc(5rem+var(--chain-cols)*(max(var(--chain-value),2.875rem)+0.5rem))] min-[88rem]:min-w-[calc(5rem+var(--chain-cols)*(max(var(--chain-value),3.25rem)+1rem))]"
              style={chainWidth}
            >
              <TableHeader className="bg-surface sticky top-0 z-30 [&_tr]:border-line">
                {/* Section headers row */}
                <TableRow className="hover:bg-transparent">
                  {visibleCeColumns.length > 0 && (
                    <TableHead className="text-profit border-line h-7 border-r text-center font-semibold first:pl-2 [--tw-border-style:var(--rule-style)]">
                      CALLS
                    </TableHead>
                  )}
                  <TableHead className="bg-raised h-7 w-20 min-w-20 text-center" />
                  {visiblePeColumns.length > 0 && (
                    <TableHead className="text-loss border-line h-7 border-l text-center font-semibold last:pr-2 [--tw-border-style:var(--rule-style)]">
                      PUTS
                    </TableHead>
                  )}
                </TableRow>
                {/* Column headers row */}
                <TableRow className="hover:bg-transparent">
                  {visibleCeColumns.length > 0 && (
                    <TableHead className="border-line border-r p-0 first:pl-0 [--tw-border-style:var(--rule-style)]">
                      <div className="flex">
                        {visibleCeColumns.map((key) => (
                          <div
                            key={key}
                            className={cn(
                              'min-w-0 flex-1 truncate px-2 py-2 md:max-[88rem]:px-1 md:max-[88rem]:tracking-normal',
                              columnAlignClass(key),
                              !phoneCeColumns.includes(key) && 'max-md:hidden'
                            )}
                          >
                            {COLUMN_DEFINITIONS.find((c) => c.key === key)?.label}
                          </div>
                        ))}
                      </div>
                    </TableHead>
                  )}
                  <TableHead className="bg-raised w-20 min-w-20 text-center first:pl-2 last:pr-2">
                    Strike
                  </TableHead>
                  {visiblePeColumns.length > 0 && (
                    <TableHead className="border-line border-l p-0 last:pr-0 [--tw-border-style:var(--rule-style)]">
                      <div className="flex">
                        {visiblePeColumns.map((key) => (
                          <div
                            key={key}
                            className={cn(
                              'min-w-0 flex-1 truncate px-2 py-2 md:max-[88rem]:px-1 md:max-[88rem]:tracking-normal',
                              columnAlignClass(key),
                              !phonePeColumns.includes(key) && 'max-md:hidden'
                            )}
                          >
                            {COLUMN_DEFINITIONS.find((c) => c.key === key)?.label}
                          </div>
                        ))}
                      </div>
                    </TableHead>
                  )}
                </TableRow>
              </TableHeader>
              {data
                ? data.chain.map((strike) => (
                    <OptionChainRow
                      key={strike.strike}
                      strike={strike}
                      previousStrike={previousDataRef.current.get(strike.strike)}
                      maxBarValue={maxBarValue}
                      visibleCeColumns={visibleCeColumns}
                      visiblePeColumns={visiblePeColumns}
                      phoneCeColumns={phoneCeColumns}
                      phonePeColumns={phonePeColumns}
                      barDataSource={barDataSource}
                      barStyle={barStyle}
                      optionExchange={optionExchange}
                      onPlaceOrder={handlePlaceOrder}
                    />
                  ))
                : skeletonStrikes(strikeCount).map(({ offset, place }) => (
                    <OptionChainSkeletonRow
                      key={offset}
                      place={place}
                      visibleCeColumns={visibleCeColumns}
                      visiblePeColumns={visiblePeColumns}
                      phoneCeColumns={phoneCeColumns}
                      phonePeColumns={phonePeColumns}
                    />
                  ))}
            </Table>
          </div>

          {data && (
            <div className="border-line text-text-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t px-3 py-2 text-xs leading-4 [--tw-border-style:var(--rule-style)] xl:px-4">
              <div className="flex items-center gap-3">
                <div className="flex items-center gap-2">
                  {isStreaming ? (
                    <Wifi className="text-text-2 size-4" />
                  ) : (
                    <WifiOff className="text-text-2 size-4" />
                  )}
                  <Badge
                    variant={
                      isPaused
                        ? 'status-off'
                        : isStreaming
                          ? 'status-done'
                          : isConnected
                            ? 'status-working'
                            : 'status-failed'
                    }
                    className="bg-raised rounded-full px-2 py-0.5"
                  >
                    {isPaused
                      ? 'Paused'
                      : isStreaming
                        ? `Streaming ${streamingSymbols} symbols`
                        : isConnected
                          ? 'Polling'
                          : 'Disconnected'}
                  </Badge>
                </div>
                <div className="text-text-3">
                  Bar: {barDataSource === 'oi' ? 'OI' : 'Volume'} ({barStyle})
                </div>
              </div>
              <div className="text-text-3 font-mono max-md:w-full">
                Last Update: {lastUpdate ? lastUpdate.toLocaleTimeString() : '-'}
              </div>
            </div>
          )}

          {/* Place Order Dialog */}
          <PlaceOrderDialog
            open={orderDialog?.open ?? false}
            onOpenChange={handleOrderDialogClose}
            symbol={orderDialog?.symbol}
            exchange={orderDialog?.exchange}
            action={orderDialog?.action}
            quantity={orderDialog?.quantity}
            lotSize={orderDialog?.lotSize}
            tickSize={orderDialog?.tickSize}
            strategy="OptionChain"
          />
        </>
      )}
    </div>
  )
}

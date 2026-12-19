import { Check, ChevronsUpDown, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'

export interface SymbolHeaderProps {
  exchanges: Array<{ value: string; label: string }>
  selectedExchange: string
  onExchangeChange: (v: string) => void

  underlyings: string[]
  selectedUnderlying: string
  onUnderlyingChange: (u: string) => void
  underlyingOpen: boolean
  onUnderlyingOpenChange: (open: boolean) => void

  expiries: string[]
  selectedExpiry: string
  onExpiryChange: (e: string) => void

  spotPrice: number | null
  futuresPrice: number | null
  lotSize: number | null
  atmIv: number | null
  daysToExpiry: number | null

  onRefresh: () => void
  isRefreshing: boolean
  connectionStatus: 'live' | 'refreshing' | 'stale' | 'idle'
}

interface MetricCellProps {
  label: string
  value: string
  sub?: string
}

/*
 * One fact that drives the payoff. Label over value on desktop and phone;
 * label beside value on tablet, where the band is 48 high and the five cells
 * share its width. Futures and ATM IV carry no colour: they are facts, not P&L.
 * The sub (the futures basis, "days to expiry") drops under the value when a
 * phone cell is too narrow for both, rather than ending in an ellipsis.
 */
function MetricCell({ label, value, sub }: MetricCellProps) {
  return (
    <div className="flex min-w-0 flex-col justify-center gap-0.5 border-line px-3 py-2 [--tw-border-style:var(--rule-style)] max-md:border-b max-md:[&:not(:nth-child(3n))]:border-r md:border-r md:px-4 lg:max-xl:flex-auto lg:max-xl:flex-row lg:max-xl:px-3 lg:max-xl:items-baseline lg:max-xl:gap-2 lg:max-xl:py-0">
      <span className="text-[11px] font-medium uppercase leading-4 tracking-[0.06em] text-text-3 whitespace-nowrap">
        {label}
      </span>
      <span className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
        <span className="font-mono text-sm leading-5 whitespace-nowrap text-foreground tabular-nums md:text-base xl:text-lg xl:leading-6">
          {value}
        </span>
        {sub && <span className="text-xs whitespace-nowrap text-text-3">{sub}</span>}
      </span>
    </div>
  )
}

export function SymbolHeader({
  exchanges,
  selectedExchange,
  onExchangeChange,
  underlyings,
  selectedUnderlying,
  onUnderlyingChange,
  underlyingOpen,
  onUnderlyingOpenChange,
  expiries,
  selectedExpiry,
  onExpiryChange,
  spotPrice,
  futuresPrice,
  lotSize,
  atmIv,
  daysToExpiry,
  onRefresh,
  isRefreshing,
  connectionStatus,
}: SymbolHeaderProps) {
  const statusLabel =
    connectionStatus === 'live'
      ? 'Live'
      : connectionStatus === 'refreshing'
        ? 'Refreshing'
        : connectionStatus === 'stale'
          ? 'Stale'
          : 'Idle'
  const isLive = connectionStatus === 'live'

  return (
    <div
      data-testid="symbol-header"
      className="relative min-w-0 max-w-full border-b border-line bg-surface [--tw-border-style:var(--rule-style)] xl:flex xl:items-stretch"
    >
      {/* Selectors: what is being analysed. */}
      <div className="flex min-w-0 items-center gap-3 border-b border-line px-3 py-2 [--tw-border-style:var(--rule-style)] md:px-4 xl:shrink-0 xl:flex-col xl:items-start xl:justify-center xl:gap-1 xl:border-r xl:border-b-0 xl:py-2.5">
        {/* A plain word, never the accent: it must not read as Analyzer mode. */}
        <span className="hidden text-[11px] font-medium uppercase leading-4 tracking-[0.06em] text-text-3 md:inline">
          Analyzing
        </span>

        <div
          data-testid="symbol-selectors"
          className="grid w-full min-w-0 grid-cols-[80fr_148fr_122fr] items-stretch gap-1.5 md:w-auto md:grid-cols-[92px_128px_120px] xl:grid-cols-[76px_104px_104px]"
        >
          {/* Exchange */}
          <Select value={selectedExchange} onValueChange={onExchangeChange}>
            <SelectTrigger
              aria-label="Derivative exchange"
              className="data-[size=default]:h-11 w-full min-w-0 font-mono md:data-[size=default]:h-8"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {exchanges.map((e) => (
                <SelectItem key={e.value} value={e.value}>
                  {e.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {/* Underlying */}
          <Popover open={underlyingOpen} onOpenChange={onUnderlyingOpenChange}>
            <PopoverTrigger asChild>
              <Button
                variant="outline"
                role="combobox"
                aria-label="Underlying"
                aria-expanded={underlyingOpen}
                className="h-11 w-full min-w-0 justify-between border-edge bg-raised pr-[7px] pl-[9px] font-mono font-normal hover:bg-raised data-[state=open]:border-brand data-[state=open]:bg-raised md:h-8"
              >
                <span className="truncate">{selectedUnderlying || 'Select'}</span>
                <ChevronsUpDown className="size-4 text-text-3" />
              </Button>
            </PopoverTrigger>
            <PopoverContent className="w-56 p-0">
              <Command>
                <CommandInput aria-label="Search underlyings" placeholder="Search symbol..." />
                <CommandList>
                  <CommandEmpty>No symbol found.</CommandEmpty>
                  <CommandGroup>
                    {underlyings.map((u) => (
                      <CommandItem
                        key={u}
                        value={u}
                        onSelect={() => {
                          onUnderlyingChange(u)
                          onUnderlyingOpenChange(false)
                        }}
                        className="font-mono"
                      >
                        <Check
                          className={cn(
                            'size-4',
                            selectedUnderlying === u ? 'opacity-100' : 'opacity-0'
                          )}
                        />
                        {u}
                      </CommandItem>
                    ))}
                  </CommandGroup>
                </CommandList>
              </Command>
            </PopoverContent>
          </Popover>

          {/* Expiry */}
          <Select value={selectedExpiry} onValueChange={onExpiryChange}>
            <SelectTrigger
              aria-label="Option expiry"
              className="data-[size=default]:h-11 w-full min-w-0 font-mono md:data-[size=default]:h-8"
            >
              <SelectValue placeholder="Expiry" />
            </SelectTrigger>
            <SelectContent>
              {expiries.map((ex) => (
                <SelectItem key={ex} value={ex} className="font-mono">
                  {ex}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Facts that drive the payoff, then the feed status and Refresh. */}
      <div
        data-testid="symbol-metrics"
        className="grid min-w-0 grid-cols-3 md:flex md:items-stretch lg:max-xl:h-12 xl:flex-1"
      >
        <MetricCell label="Spot" value={spotPrice !== null ? formatIndian(spotPrice, 2) : '--'} />
        <MetricCell
          label="Futures"
          value={futuresPrice !== null ? formatIndian(futuresPrice, 2) : '--'}
          sub={
            spotPrice !== null && futuresPrice !== null
              ? `${futuresPrice > spotPrice ? '+' : ''}${formatIndian(futuresPrice - spotPrice, 2)}`
              : undefined
          }
        />
        <MetricCell label="ATM IV" value={atmIv !== null ? `${atmIv.toFixed(2)}%` : '--'} />
        <MetricCell
          label="DTE"
          value={daysToExpiry !== null ? `${daysToExpiry.toFixed(0)}` : '--'}
          sub={daysToExpiry !== null ? 'days to expiry' : undefined}
        />
        <MetricCell label="Lot Size" value={lotSize !== null ? formatIndian(lotSize, 0) : '--'} />

        {/* Phone: the sixth cell. Tablet: the right end of the selectors band. Desktop: the end of this band. */}
        <div className="flex items-center justify-end gap-3 border-b border-line px-3 py-2 [--tw-border-style:var(--rule-style)] md:border-b-0 md:px-4 md:py-0 md:max-xl:absolute md:max-xl:top-0 md:max-xl:right-0 md:max-xl:h-12 xl:ml-auto">
          {/* Live indicator */}
          <div className="flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className={cn(
                'size-1.5 rounded-full',
                isLive ? 'bg-profit' : connectionStatus === 'stale' ? 'bg-warning' : 'bg-text-3'
              )}
            />
            <span aria-live="polite" className="text-xs text-text-2">
              {statusLabel}
            </span>
          </div>

          <Button
            variant="secondary"
            size="sm"
            onClick={onRefresh}
            disabled={isRefreshing}
            className="max-md:size-11 max-md:px-0 max-md:[&>span]:sr-only"
          >
            <RefreshCw className={cn('size-4', isRefreshing && 'animate-spin')} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>
    </div>
  )
}

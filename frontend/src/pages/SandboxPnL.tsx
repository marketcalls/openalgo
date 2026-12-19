import { ChevronRight, Download, Receipt } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router'
import { type Figure, FigureLine, StatStrip } from '@/components/sandbox/PnLSummary'
import { DailyView, HoldingsView, PositionsView, TradesView } from '@/components/sandbox/PnLViews'
import {
  getPnLColor,
  type Money,
  type SandboxData,
  type Summary,
} from '@/components/sandbox/pnlTypes'
import { SandboxBand, SandboxBandText, SandboxSectionNav } from '@/components/sandbox/SandboxParts'
import {
  FIGURE,
  INSET,
  MICRO,
  RULE,
  SEGMENTED_LIST,
  SEGMENTED_TRIGGER,
} from '@/components/sandbox/sandboxLook'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn, makeFormatCurrency } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'

/** Four views share a phone's width with the export button, so their labels stay at 12. */
const VIEW_TRIGGER = cn(SEGMENTED_TRIGGER, 'px-1 text-xs md:px-[7px]')

/** What each view is called above its table. */
const VIEW_TITLES: Record<string, string> = {
  daily: 'Date-wise P&L Report',
  positions: 'Position-wise P&L',
  holdings: 'Holdings P&L (T+1 Settled)',
  trades: 'Recent Trades (Last 50)',
}

export default function SandboxPnL() {
  const { user } = useAuthStore()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const [data, setData] = useState<SandboxData | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [activeTab, setActiveTab] = useState('daily')
  // Below 768 the tables become one list row per entry.
  const phone = useMediaQuery(PHONE_QUERY)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time data load on mount; fetchData has no reactive inputs // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no inputs, so no reply can be superseded, and a reply after unmount only sets state React ignores
  useEffect(() => {
    fetchData()
  }, [])

  const fetchData = async () => {
    try {
      const response = await fetch('/sandbox/mypnl/api/data', {
        credentials: 'include',
      })
      if (response.ok) {
        const result = await response.json()
        if (result.status === 'success') {
          setData(result.data)
        }
      }
    } catch (_error) {
    } finally {
      setIsLoading(false)
    }
  }

  const handleExport = (type: 'daily' | 'positions' | 'holdings' | 'trades') => {
    // Trigger download by navigating to the export endpoint
    window.location.href = `/sandbox/mypnl/export/${type}`
  }

  // A figure the server did not send reads as the missing-value dash, never 0.00.
  const money: Money = (value) =>
    value === undefined || value === null ? '--' : formatCurrency(value)

  if (isLoading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div aria-hidden="true">
          <SandboxBand>
            <Skeleton className="h-4 w-72 max-w-full" />
          </SandboxBand>
          {[6, 3].map((cells) => (
            <div key={cells} className={cn('flex flex-col gap-3 border-b py-3', RULE, INSET)}>
              <Skeleton className="h-3 w-16" />
              <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
                {Array.from({ length: cells }, (_, cell) => (
                  <div key={cell} className="flex flex-col gap-2">
                    <Skeleton className="h-3 w-20" />
                    <Skeleton className="h-6 w-28" />
                  </div>
                ))}
              </div>
            </div>
          ))}
          <div className={cn('flex h-10 items-center border-b', RULE, INSET)}>
            <Skeleton className="h-7 w-72 max-w-full" />
          </div>
          {[0, 1, 2, 3, 4, 5, 6, 7].map((row) => (
            <div key={row} className={cn('border-grid flex h-9 items-center border-b', INSET)}>
              <Skeleton className="h-3.5 w-full" />
            </div>
          ))}
        </div>
      </div>
    )
  }

  const summary: Partial<Summary> = data?.summary ?? {}

  const realized: Figure = { label: 'Realized P&L', value: summary.today_realized_pnl, pnl: true }
  const positionsMtm: Figure = {
    label: 'Positions MTM',
    value: summary.positions_unrealized_pnl,
    pnl: true,
    caption: 'Unrealized',
  }
  const holdingsMtm: Figure = {
    label: 'Holdings MTM',
    value: summary.holdings_unrealized_pnl,
    pnl: true,
    caption: 'Unrealized',
  }
  const totalMtm: Figure = {
    label: 'Total MTM',
    value: summary.today_total_mtm,
    pnl: true,
    size: 'xl',
  }
  const todayCharges: Figure = { label: 'Charges', value: summary.today_charges }
  const netOfCharges: Figure = {
    label: 'Net of Charges',
    value: summary.today_net_mtm,
    pnl: true,
    size: 'xl',
  }
  const allTime: Figure = {
    label: 'All-Time P&L',
    value: summary.all_time_realized_pnl,
    pnl: true,
    size: 'lg',
  }
  const lifetimeCharges: Figure = { label: 'Charges', value: summary.total_charges, size: 'lg' }
  const realizedNet: Figure = {
    label: 'Realized Net of Charges',
    value: summary.all_time_net_realized_pnl,
    pnl: true,
    size: 'lg',
  }

  const transactionCosts = (
    <Button
      asChild
      variant={phone ? 'ghost' : 'outline'}
      className={cn(
        phone &&
          'text-foreground h-11 w-full justify-start rounded-none border-0 border-b px-3 text-base',
        phone && RULE,
        'md:h-9 xl:h-8'
      )}
    >
      <Link to="/sandbox/commissions?tab=report">
        <Receipt />
        Transaction Costs
        {phone && <ChevronRight className="text-text-3 ml-auto" />}
      </Link>
    </Button>
  )

  const exportButton = () => {
    const rows =
      activeTab === 'daily'
        ? data?.daily_pnl
        : activeTab === 'positions'
          ? data?.positions
          : activeTab === 'holdings'
            ? data?.holdings
            : data?.trades
    if (!rows || rows.length === 0) return null
    const label = activeTab === 'trades' ? 'Export All CSV' : 'Export CSV'
    const type = activeTab as 'daily' | 'positions' | 'holdings' | 'trades'
    return phone ? (
      <Button
        variant="ghost"
        size="icon-touch"
        aria-label={label}
        onClick={() => handleExport(type)}
        className="shrink-0"
      >
        <Download />
      </Button>
    ) : (
      <Button
        variant="outline"
        onClick={() => handleExport(type)}
        className="ml-auto h-9 xl:h-7 xl:px-[9px] xl:text-xs"
      >
        <Download />
        {label}
      </Button>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <h1 className="sr-only">My P&L History</h1>
      <SandboxSectionNav />
      <SandboxBand>
        <SandboxBandText>Track your daily and historical profit & loss</SandboxBandText>
        {!phone && transactionCosts}
      </SandboxBand>

      {/* Today reads as a sum ending in the net; lifetime follows. P&L before charges, as a position book is. */}
      {phone ? (
        <>
          <div className={cn('flex flex-col gap-1 border-b py-3', RULE, INSET)}>
            <div className={MICRO}>{netOfCharges.label}</div>
            <div
              className={cn(
                FIGURE,
                'text-[32px] leading-10 font-medium',
                summary.today_net_mtm === undefined
                  ? 'text-text-3'
                  : getPnLColor(summary.today_net_mtm)
              )}
            >
              {money(summary.today_net_mtm)}
            </div>
            <div className="text-text-3 text-xs leading-4">Today</div>
          </div>
          <div className={cn(MICRO, 'flex h-7 items-end', INSET)}>Today</div>
          {[realized, positionsMtm, holdingsMtm, totalMtm, todayCharges].map((figure) => (
            <FigureLine key={figure.label} figure={figure} money={money} />
          ))}
          <div className={cn(MICRO, 'flex h-7 items-end', INSET)}>Lifetime</div>
          {[allTime, lifetimeCharges, realizedNet].map((figure) => (
            <FigureLine key={figure.label} figure={figure} money={money} />
          ))}
          {transactionCosts}
        </>
      ) : (
        <>
          <StatStrip
            title="Today"
            figures={[realized, positionsMtm, holdingsMtm, totalMtm, todayCharges, netOfCharges]}
            money={money}
            columns="grid-cols-3 xl:grid-cols-[repeat(3,minmax(0,1fr))_minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1.5fr)]"
          />
          <StatStrip
            title="Lifetime"
            figures={[allTime, lifetimeCharges, realizedNet]}
            money={money}
            columns="grid-cols-3"
          />
        </>
      )}

      {/* Views: one switch on the table it controls, with that view's export. */}
      <Tabs value={activeTab} onValueChange={setActiveTab} className="gap-0">
        <div
          className={cn(
            'flex min-h-14 items-center gap-3 border-b py-2 md:min-h-10 md:py-1.5',
            RULE,
            INSET
          )}
        >
          <div className="min-w-0 flex-1 overflow-x-auto md:flex-none">
            <TabsList className={SEGMENTED_LIST}>
              <TabsTrigger value="daily" className={VIEW_TRIGGER}>
                Date-wise P&L
              </TabsTrigger>
              <TabsTrigger value="positions" className={VIEW_TRIGGER}>
                Positions
              </TabsTrigger>
              <TabsTrigger value="holdings" className={VIEW_TRIGGER}>
                Holdings
              </TabsTrigger>
              <TabsTrigger value="trades" className={VIEW_TRIGGER}>
                Recent Trades
              </TabsTrigger>
            </TabsList>
          </div>
          <div className="text-text-2 hidden min-w-0 truncate text-sm font-medium md:block">
            {VIEW_TITLES[activeTab]}
          </div>
          {exportButton()}
        </div>
        {/* A phone's band has no room for the title, so it sits over the list: it carries
            the "(Last 50)" and "(T+1 Settled)" notes the tab labels leave out. */}
        <p className={cn('text-text-2 pt-2 text-xs leading-4 md:hidden', INSET)}>
          {VIEW_TITLES[activeTab]}
        </p>

        {/* Date-wise P&L Tab */}
        <TabsContent value="daily">
          <DailyView rows={data?.daily_pnl} money={money} phone={phone} />
        </TabsContent>

        {/* Positions Tab */}
        <TabsContent value="positions">
          <PositionsView rows={data?.positions} money={money} phone={phone} />
        </TabsContent>

        {/* Holdings Tab */}
        <TabsContent value="holdings">
          <HoldingsView rows={data?.holdings} money={money} phone={phone} />
        </TabsContent>

        {/* Recent Trades Tab */}
        <TabsContent value="trades">
          <TradesView rows={data?.trades} money={money} phone={phone} />
        </TabsContent>
      </Tabs>
    </div>
  )
}

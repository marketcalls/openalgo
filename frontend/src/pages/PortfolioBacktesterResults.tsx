/**
 * Portfolio Backtester report — a dedicated page for the result of one run.
 *
 * Kept off the builder page so a long report does not sit permanently below
 * the form: the result lives in usePortfolioBacktestStore, set by the builder
 * right before it navigates here.
 */
import { CircleAlert, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { downloadTearsheet } from '@/api/portfolio'
import {
  CorrelationTab,
  DrawdownTab,
  OverviewTab,
  PeriodReturnsTab,
  PnlTab,
  ReturnsTab,
  RollingTab,
  StatsTab,
} from '@/components/portfolio/ReportTabsCore'
import {
  AllocationTab,
  AttributionTab,
  CompareTab,
  CrisisTab,
  HealthTab,
  RobustnessTab,
  StructureTab,
} from '@/components/portfolio/ReportTabsMore'
import { num, pct } from '@/components/portfolio/reportFormat'
import { Notice, StatStrip, ToolHeader, ToolPage } from '@/components/portfolio/ToolParts'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { formatDate, formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { usePortfolioBacktestStore } from '@/stores/portfolioBacktestStore'

/** A tab in the strip: it keeps its width and scrolls with the rest; 44 to tap on phones. */
const TAB = 'h-9 flex-none max-md:h-11'

/*
 * The strip scrolls sideways when the fifteen tabs do not fit. Its height follows the tabs, so a
 * phone's 44 tab and a visible scrollbar both fit, and the 1px under the tabs keeps the whole 2px
 * underline inside the clip. The scrollbar stays visible for a pointer, and a fade at the right
 * edge shows there is more: it is the strip's last item, sticky at the edge, so at the end of the
 * strip it sits after the last tab rather than over it.
 */
const TAB_STRIP = cn(
  'bg-surface h-auto w-full overflow-x-auto overflow-y-hidden px-1 pb-px [scrollbar-width:thin] xl:px-2',
  "after:pointer-events-none after:sticky after:right-0 after:z-[1] after:w-12 after:flex-none after:bg-linear-to-l after:from-surface after:to-transparent after:content-['']"
)

export default function PortfolioBacktesterResults() {
  const navigate = useNavigate()
  const { result, request } = usePortfolioBacktestStore()
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!result || !result.metrics) {
    return (
      <ToolPage>
        <div className="flex flex-col items-center gap-3 px-4 py-16 text-center">
          <p className="text-text-2 text-sm leading-5">
            No backtest result to show. Run a backtest first.
          </p>
          <Button className="max-md:h-11" onClick={() => navigate('/portfolio-backtester')}>
            Go to Portfolio Backtester
          </Button>
        </div>
      </ToolPage>
    )
  }

  const m = result.metrics
  const warnings = Object.keys(result.meta.data_warnings ?? {})
  const totalReturn = result.equity.length
    ? result.equity[result.equity.length - 1].value / result.meta.initial_capital - 1
    : null

  const exportTearsheet = async () => {
    if (!request) return
    setExporting(true)
    setError(null)
    try {
      await downloadTearsheet(request)
    } catch (err: unknown) {
      const e = err as { message?: string }
      setError(e.message ?? 'tearsheet export failed')
    } finally {
      setExporting(false)
    }
  }

  return (
    <ToolPage>
      <ToolHeader
        title="Backtest Report"
        showTitleOnPhone
        description={
          <>
            {formatDate(result.meta.start)} to {formatDate(result.meta.end)}
            {result.meta.benchmark ? ` · benchmark ${result.meta.benchmark}` : ''}
          </>
        }
        stackActions
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              className="max-md:h-11 max-md:text-sm"
              onClick={exportTearsheet}
              disabled={exporting || !request}
              title="Full openstatz tearsheet as a self-contained HTML file"
            >
              {exporting ? 'Building…' : 'Tearsheet'}
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="max-md:h-11 max-md:text-sm"
              onClick={() => navigate('/portfolio-backtester')}
            >
              Back to Builder
            </Button>
          </>
        }
      />

      {/* The headline figures stay in view on every tab, so the result being judged
          never scrolls away behind another tab. */}
      <StatStrip
        dense
        // A rem breakpoint: Tailwind sorts a px one before md, so md would win at every width.
        cols="grid-cols-2 md:grid-cols-4 min-[87.5rem]:grid-cols-8"
        items={[
          {
            label: 'Total Return',
            value: pct(totalReturn),
            sub: `${formatIndian(result.meta.sessions, 0)} sessions`,
            tone: totalReturn === null ? undefined : totalReturn >= 0 ? 'good' : 'bad',
          },
          { label: 'CAGR', value: pct(m.cagr), sub: `benchmark ${pct(m.benchmark_cagr)}` },
          { label: 'Max Drawdown', value: pct(m.max_drawdown), tone: 'bad' },
          {
            label: 'Effective Holdings',
            value: num(result.diversification.effective_holdings, 1),
            sub: `of ${result.diversification.holdings} names`,
          },
          { label: 'Sharpe', value: num(m.sharpe) },
          { label: 'Sortino', value: num(m.sortino) },
          {
            label: 'Up / Down Capture',
            value: `${num(m.up_capture)} / ${num(m.down_capture)}`,
            sub: "of the benchmark's moves",
          },
          {
            label: 'Cost Drag',
            value: pct(result.rebalancing.cost_drag),
            sub: `${result.rebalancing.count} rebalances`,
          },
        ]}
      />

      {(error || warnings.length > 0) && (
        <div className="flex flex-col gap-2 p-3 xl:p-4">
          {error && (
            <Notice tone="loss">
              <CircleAlert aria-hidden="true" />
              <div>{error}</div>
            </Notice>
          )}

          {warnings.length > 0 && (
            <Notice tone="warning">
              <TriangleAlert aria-hidden="true" />
              <div>
                <span className="text-warning font-medium">Check the data: </span>
                {warnings.join(', ')} moved far enough in one session to look like an unadjusted
                split or bonus. Re-ingest that history before trusting these numbers.
              </div>
            </Notice>
          )}
        </div>
      )}

      <Tabs defaultValue="overview" className="gap-0">
        <TabsList className={TAB_STRIP}>
          <TabsTrigger className={TAB} value="overview">
            Overview
          </TabsTrigger>
          <TabsTrigger className={TAB} value="returns">
            Cumulative Returns
          </TabsTrigger>
          <TabsTrigger className={TAB} value="stats">
            Performance Stats
          </TabsTrigger>
          <TabsTrigger className={TAB} value="pnl">
            Itemised P&amp;L
          </TabsTrigger>
          <TabsTrigger className={TAB} value="correlation">
            Correlation
          </TabsTrigger>
          <TabsTrigger className={TAB} value="drawdown">
            Drawdown
          </TabsTrigger>
          <TabsTrigger className={TAB} value="periodreturns">
            Returns
          </TabsTrigger>
          <TabsTrigger className={TAB} value="rolling">
            Rolling Stats
          </TabsTrigger>
          <TabsTrigger className={TAB} value="compare">
            Compare
          </TabsTrigger>
          <TabsTrigger className={TAB} value="robustness">
            Robustness
          </TabsTrigger>
          <TabsTrigger className={TAB} value="allocation">
            Allocation
          </TabsTrigger>
          <TabsTrigger className={TAB} value="structure">
            Structure
          </TabsTrigger>
          <TabsTrigger className={TAB} value="attribution">
            Attribution
          </TabsTrigger>
          <TabsTrigger className={TAB} value="crisis">
            Crisis
          </TabsTrigger>
          <TabsTrigger className={TAB} value="health">
            Health
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview">
          <OverviewTab result={result} />
        </TabsContent>
        <TabsContent value="returns">
          <ReturnsTab result={result} />
        </TabsContent>
        <TabsContent value="stats">
          <StatsTab result={result} />
        </TabsContent>
        <TabsContent value="pnl">
          <PnlTab result={result} />
        </TabsContent>
        <TabsContent value="correlation">
          <CorrelationTab result={result} />
        </TabsContent>
        <TabsContent value="drawdown">
          <DrawdownTab result={result} />
        </TabsContent>
        <TabsContent value="periodreturns">
          <PeriodReturnsTab result={result} />
        </TabsContent>
        <TabsContent value="rolling">
          <RollingTab result={result} />
        </TabsContent>
        <TabsContent value="compare">
          <CompareTab result={result} />
        </TabsContent>
        <TabsContent value="robustness">
          <RobustnessTab result={result} />
        </TabsContent>
        <TabsContent value="allocation">
          <AllocationTab result={result} />
        </TabsContent>
        <TabsContent value="structure">
          <StructureTab result={result} />
        </TabsContent>
        <TabsContent value="attribution">
          <AttributionTab result={result} />
        </TabsContent>
        <TabsContent value="crisis">
          <CrisisTab result={result} />
        </TabsContent>
        <TabsContent value="health">
          <HealthTab result={result} />
        </TabsContent>
      </Tabs>
    </ToolPage>
  )
}

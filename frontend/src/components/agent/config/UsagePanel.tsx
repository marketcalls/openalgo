/**
 * The agent's usage by IST week: totals, tokens per day by who started the
 * work, billed tokens against tokens on the trader's plan, and each bot's share,
 * with this month's API spend kept beside them.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useId, useState } from 'react'
import {
  getUsageWeek,
  type UsageBotLine,
  type UsageFigures,
  type UsageWeek,
  usageWeekKey,
} from '@/api/agentUsage'
import { formatCost, formatTokens } from '@/components/agent/UsageBadge'
import { CardSkeleton, RowsBoundary, Toggle } from '@/components/agent/viz/chartFrame'
import { NativeSelect } from '@/components/ui/native-select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { dashboardMarkup } from '@/lib/agent/dataView'
import { billingChart, ON_YOUR_PLAN, sourceChart, type UsageChart } from '@/lib/agent/usageCharts'
import { SettingsGroup } from './SettingsList'

const DashboardChart = lazy(async () => ({
  default: (await import('@/components/agent/viz/DashboardChart')).DashboardChart,
}))

/** How far back the picker reaches; the server reads up to a year. */
const WEEKS_SHOWN = 13

const UNREADABLE = 'Could not read the agent usage. Reload the page to try again.'

const PLAN_NOTE =
  'On your plan is ChatGPT plan and engine usage: your plan pays for it, so it has no per-token cost here.'

function weekName(weeksAgo: number): string {
  if (weeksAgo === 0) return 'This week'
  if (weeksAgo === 1) return 'Last week'
  return `${weeksAgo} weeks ago`
}

function monthName(month: string): string {
  const date = new Date(`${month}-01T00:00:00Z`)
  return Number.isNaN(date.getTime())
    ? month
    : date.toLocaleString('en-US', { month: 'long', timeZone: 'UTC' })
}

function unpricedNote(unpriced: number): string | null {
  if (unpriced <= 0) return null
  return unpriced === 1
    ? '1 answer used a model with no published price, so its cost is not counted.'
    : `${formatTokens(unpriced)} answers used models with no published price, so their cost is not counted.`
}

/** What a bot's billed usage cost and the tokens on the trader's plan, as the report says it. */
function spendText(figures: UsageFigures): string {
  if (figures.billed_tokens === 0) return ON_YOUR_PLAN
  const extras = [
    figures.unpriced > 0 ? `${formatTokens(figures.unpriced)} unpriced` : null,
    figures.plan_tokens > 0 ? `${formatTokens(figures.plan_tokens)} on your plan` : null,
  ].filter((extra): extra is string => extra !== null)
  const cost = formatCost(figures.cost_usd)
  if (extras.length === 0) return cost
  const last = extras.pop()
  return `${[cost, ...extras].join(', ')} and ${last}`
}

function serverMessage(cause: unknown): string | null {
  const message = (cause as { response?: { data?: { message?: unknown } } } | null)?.response?.data
    ?.message
  return typeof message === 'string' && message.trim() ? message : null
}

export function UsagePanel() {
  const [weeksAgo, setWeeksAgo] = useState(0)
  const week = useQuery({
    queryKey: usageWeekKey(weeksAgo),
    queryFn: () => getUsageWeek(weeksAgo),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
  const pickerId = useId()
  return (
    <SettingsGroup
      label="Usage"
      actions={
        <NativeSelect
          id={pickerId}
          aria-label="Week"
          className="h-9 md:h-8"
          value={weeksAgo}
          onChange={(event) => setWeeksAgo(Number(event.target.value))}
        >
          {Array.from({ length: WEEKS_SHOWN }, (_, index) => (
            <option key={index} value={index}>
              {weekName(index)}
            </option>
          ))}
        </NativeSelect>
      }
      footnote={`${PLAN_NOTE} Weeks run Monday to Sunday on the Indian clock (IST). Not recorded is usage from before OpenAlgo kept who started the work.`}
    >
      {week.data ? (
        <WeekBody week={week.data} />
      ) : week.isError ? (
        <p role="alert" className="px-3 py-4 text-sm text-loss md:px-4">
          {serverMessage(week.error) ?? UNREADABLE}
        </p>
      ) : (
        <p className="px-3 py-4 text-sm text-text-2 md:px-4">Reading the usage...</p>
      )}
    </SettingsGroup>
  )
}

function WeekBody({ week }: { week: UsageWeek }) {
  const unpriced = unpricedNote(week.total.unpriced)
  const month = `${monthName(week.month.month)} so far: ${formatCost(week.month.spent_usd)} API spend.`
  return (
    <>
      <div className="space-y-3 px-3 py-4 md:px-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <p className="text-sm font-medium text-foreground">{week.label}</p>
          <p className="text-xs text-text-2">{month}</p>
        </div>
        {week.total.tokens === 0 ? (
          <p className="text-sm text-text-2">No agent usage in this week.</p>
        ) : (
          <>
            <Totals total={week.total} />
            {unpriced ? <p className="text-xs text-text-2">{unpriced}</p> : null}
          </>
        )}
      </div>
      {week.total.tokens > 0 ? (
        <>
          <div className="px-3 py-4 md:px-4">
            <ChartCard title="Tokens by source, per day" usage={sourceChart(week)} />
          </div>
          <div className="px-3 py-4 md:px-4">
            <ChartCard title="Tokens by billing, per day" usage={billingChart(week)} />
          </div>
          <div className="px-3 py-4 md:px-4">
            <BotTable bots={week.bots} />
          </div>
        </>
      ) : null}
    </>
  )
}

function Totals({ total }: { total: UsageFigures }) {
  const figures = [
    { name: 'Tokens', value: formatTokens(total.tokens) },
    { name: 'Runs', value: formatTokens(total.runs) },
    { name: 'API spend', value: formatCost(total.cost_usd) },
    { name: ON_YOUR_PLAN, value: formatTokens(total.plan_tokens) },
  ]
  return (
    <ul
      aria-label="The week in figures"
      className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line md:grid-cols-4"
    >
      {figures.map((figure) => (
        <li key={figure.name} className="flex flex-col gap-0.5 bg-surface px-3 py-2.5">
          <span className="text-xs text-text-2">{figure.name}</span>
          <span className="text-base font-semibold text-foreground tabular-nums">
            {figure.value}
          </span>
        </li>
      ))}
    </ul>
  )
}

function ChartCard({ title, usage }: { title: string; usage: UsageChart }) {
  const [side, setSide] = useState<'chart' | 'table'>('chart')
  const [failed, setFailed] = useState(false)
  const rows = <FigureTable caption={title} usage={usage} />
  const markup = dashboardMarkup(usage.chart, false, { title })
  const charted = side === 'chart' && !failed && markup !== null
  return (
    <figure className="m-0 min-w-0" aria-label={title}>
      <fieldset className="m-0 mb-2 flex flex-wrap gap-1 border-0 p-0">
        <legend className="sr-only">Show as</legend>
        <Toggle pressed={side === 'chart'} onClick={() => setSide('chart')}>
          Chart
        </Toggle>
        <Toggle pressed={side === 'table'} onClick={() => setSide('table')}>
          Table
        </Toggle>
      </fieldset>
      {charted ? (
        <RowsBoundary key={markup} rows={rows}>
          <Suspense fallback={<CardSkeleton />}>
            <DashboardChart markup={markup} marks={usage.marks} onError={() => setFailed(true)} />
          </Suspense>
        </RowsBoundary>
      ) : (
        rows
      )}
    </figure>
  )
}

function FigureTable({ caption, usage }: { caption: string; usage: UsageChart }) {
  return (
    <Table>
      <caption className="sr-only">{caption}</caption>
      <TableHeader>
        <TableRow>
          {usage.table.columns.map((column, index) => (
            <TableHead key={column} className={index > 0 ? 'text-right' : undefined}>
              {column}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {usage.table.rows.map((row) => (
          <TableRow key={row[0]}>
            {row.map((cell, index) => (
              <TableCell
                key={usage.table.columns[index]}
                className={index > 0 ? 'text-right tabular-nums' : undefined}
              >
                {cell}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function BotTable({ bots }: { bots: UsageBotLine[] }) {
  return (
    <Table aria-label="Usage by bot">
      <TableHeader>
        <TableRow>
          <TableHead>Bot</TableHead>
          <TableHead className="text-right">Tokens</TableHead>
          <TableHead className="text-right">API spend</TableHead>
          <TableHead className="text-right">Runs</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {bots.map((bot) => (
          <TableRow key={bot.key}>
            <TableCell>{bot.name}</TableCell>
            <TableCell className="text-right tabular-nums">{formatTokens(bot.tokens)}</TableCell>
            <TableCell className="text-right tabular-nums">{spendText(bot)}</TableCell>
            <TableCell className="text-right tabular-nums">{formatTokens(bot.runs)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

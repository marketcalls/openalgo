import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { UsageWeek } from '@/api/agentUsage'
import { dashboardMarkup } from '@/lib/agent/dataView'
import { billingChart, sourceChart } from '@/lib/agent/usageCharts'
import { UsagePanel } from './UsagePanel'

const getUsageWeek = vi.fn<(weeksAgo: number) => Promise<UsageWeek>>()

vi.mock('@/api/agentUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentUsage')>()),
  getUsageWeek: (weeksAgo: number) => getUsageWeek(weeksAgo),
}))

vi.mock('@/components/agent/viz/DashboardChart', () => ({
  DashboardChart: ({ markup }: { markup: string }) => <pre data-testid="chart">{markup}</pre>,
}))

const NOTHING = { tokens: 0, billed_tokens: 0, plan_tokens: 0, cost_usd: 0, unpriced: 0, runs: 0 }

function day(date: string, extra: Partial<UsageWeek['days'][number]> = {}) {
  return { date, by_source: {}, billed_tokens: 0, plan_tokens: 0, cost_usd: 0, ...extra }
}

const WEEK: UsageWeek = {
  weeks_ago: 0,
  start: '2026-12-14',
  end: '2026-12-20',
  label: '14 to 20 Dec 2026',
  days: [
    day('2026-12-14', {
      by_source: { you: 1200, routine: 5500 },
      billed_tokens: 1200,
      plan_tokens: 5500,
      cost_usd: 0.03,
    }),
    day('2026-12-15', { by_source: { chat_app: 1200 }, billed_tokens: 1200, cost_usd: 0.5 }),
    day('2026-12-16', { by_source: { bot: 3300 }, plan_tokens: 3300 }),
    day('2026-12-17'),
    day('2026-12-18'),
    day('2026-12-19'),
    day('2026-12-20', { by_source: { unknown: 1200 }, billed_tokens: 1200 }),
  ],
  sources: [
    { source: 'you', label: 'You', ...NOTHING, tokens: 1200, billed_tokens: 1200, cost_usd: 0.03 },
    { source: 'routine', label: 'Routines', ...NOTHING, tokens: 5500, plan_tokens: 5500 },
    {
      source: 'chat_app',
      label: 'Chat apps',
      ...NOTHING,
      tokens: 1200,
      billed_tokens: 1200,
      cost_usd: 0.5,
    },
    { source: 'bot', label: 'Bots', ...NOTHING, tokens: 3300, plan_tokens: 3300 },
    {
      source: 'unknown',
      label: 'Not recorded',
      ...NOTHING,
      tokens: 1200,
      billed_tokens: 1200,
      unpriced: 1,
    },
  ],
  bots: [
    {
      key: 'bot:1',
      name: 'Options desk',
      ...NOTHING,
      tokens: 6700,
      billed_tokens: 1200,
      plan_tokens: 5500,
      cost_usd: 0.5,
      runs: 2,
    },
    { key: 'bot:2', name: 'Scout', ...NOTHING, tokens: 3300, plan_tokens: 3300, runs: 1 },
    {
      key: 'builtin',
      name: 'OpenAlgo',
      ...NOTHING,
      tokens: 2400,
      billed_tokens: 2400,
      cost_usd: 0.03,
      unpriced: 1,
      runs: 1,
    },
  ],
  total: {
    tokens: 12400,
    billed_tokens: 3600,
    plan_tokens: 8800,
    cost_usd: 0.53,
    unpriced: 1,
    runs: 4,
  },
  month: { month: '2026-12', spent_usd: 0.53, unpriced: 1 },
}

const EMPTY: UsageWeek = {
  ...WEEK,
  weeks_ago: 3,
  start: '2026-11-23',
  end: '2026-11-29',
  label: '23 to 29 Nov 2026',
  days: WEEK.days.map((each) => day(each.date)),
  sources: [],
  bots: [],
  total: NOTHING,
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <UsagePanel />
    </QueryClientProvider>
  )
}

describe('UsagePanel', () => {
  beforeEach(() => {
    getUsageWeek.mockReset()
  })

  it('opens on this week with its totals, the month kept, and plan tokens on your plan', async () => {
    getUsageWeek.mockResolvedValue(WEEK)
    show()

    expect(await screen.findByText('14 to 20 Dec 2026')).toBeInTheDocument()
    expect(getUsageWeek).toHaveBeenCalledWith(0)
    const totals = screen.getByRole('list', { name: 'The week in figures' })
    expect(within(totals).getByText('12,400')).toBeInTheDocument()
    expect(within(totals).getByText('$0.5300')).toBeInTheDocument()
    expect(within(totals).getByText('8,800')).toBeInTheDocument()
    expect(within(totals).getByText('On your plan')).toBeInTheDocument()
    expect(screen.getByText(/December so far: \$0\.5300 API spend/)).toBeInTheDocument()
    expect(screen.getByText(/1 answer used a model with no published price/)).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/\bfree\b/i)
  })

  it('draws a stacked bar per day by source and a stacked area by billing', async () => {
    getUsageWeek.mockResolvedValue(WEEK)
    show()

    const [bySource, byBilling] = await screen.findAllByTestId('chart')
    expect(bySource.textContent).toContain('TimeSeries')
    expect(bySource.textContent).toContain('"bar"')
    for (const name of ['You', 'Routines', 'Chat apps', 'Bots', 'Not recorded']) {
      expect(bySource.textContent).toContain(`"${name}"`)
    }
    expect(byBilling.textContent).toContain('"area"')
    expect(byBilling.textContent).toContain('"Billed per token"')
    expect(byBilling.textContent).toContain('"On your plan"')
  })

  it('shows each chart as a table on request', async () => {
    getUsageWeek.mockResolvedValue(WEEK)
    show()

    const bySource = await screen.findByRole('figure', { name: 'Tokens by source, per day' })
    await userEvent.click(within(bySource).getByRole('button', { name: 'Table' }))

    const table = within(bySource).getByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'Routines' })).toBeInTheDocument()
    expect(within(table).getByRole('row', { name: /Mon 14 1,200 5,500/ })).toBeInTheDocument()
    expect(within(bySource).queryByTestId('chart')).not.toBeInTheDocument()
  })

  it('lists each bot with its tokens, its spend or on your plan, and its runs', async () => {
    getUsageWeek.mockResolvedValue(WEEK)
    show()

    const bots = await screen.findByRole('table', { name: 'Usage by bot' })
    expect(
      within(bots).getByRole('row', {
        name: 'Options desk 6,700 $0.5000 and 5,500 on your plan 2',
      })
    ).toBeVisible()
    expect(within(bots).getByRole('row', { name: 'Scout 3,300 On your plan 1' })).toBeVisible()
    expect(
      within(bots).getByRole('row', { name: 'OpenAlgo 2,400 $0.0300 and 1 unpriced 1' })
    ).toBeVisible()
  })

  it('reads an earlier week from the week picker', async () => {
    getUsageWeek.mockImplementation(async (weeksAgo) => (weeksAgo === 3 ? EMPTY : WEEK))
    show()
    await screen.findByText('14 to 20 Dec 2026')

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Week' }), '3 weeks ago')

    expect(await screen.findByText('23 to 29 Nov 2026')).toBeInTheDocument()
    expect(getUsageWeek).toHaveBeenLastCalledWith(3)
    expect(screen.getByText('No agent usage in this week.')).toBeInTheDocument()
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument()
    expect(screen.getByText(/December so far: \$0\.5300 API spend/)).toBeInTheDocument()
  })

  it('names the cause and the next step when the week cannot be read', async () => {
    getUsageWeek.mockRejectedValue(new Error('boom'))
    show()

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not read the agent usage. Reload the page to try again.'
    )
  })
})

describe('usage charts', () => {
  it('keeps each source in its colour when another source is missing', () => {
    const withoutYou: UsageWeek = {
      ...WEEK,
      days: WEEK.days.map((each) => ({
        ...each,
        by_source: { ...each.by_source, you: undefined },
      })),
    }
    const full = sourceChart(WEEK)
    const partial = sourceChart(withoutYou)

    expect(full.chart.series.map((series) => series.name)).toEqual([
      'You',
      'Routines',
      'Chat apps',
      'Bots',
      'Not recorded',
    ])
    expect(partial.chart.series[0].name).toBe('Routines')
    expect(partial.marks.light.series1).toBe(full.marks.light.series2)
    expect(partial.marks.dark.series1).toBe(full.marks.dark.series2)
  })

  it('draws billing in a form whose upper layer cannot dip below the lower one', () => {
    const { chart } = billingChart(WEEK)
    const markup = dashboardMarkup(chart, false, { title: 'Tokens by billing, per day' }) ?? ''

    expect(chart.stacked).toBe(true)
    expect(chart.type === 'bar' || chart.curve === 'linear').toBe(true)
    if (chart.type !== 'bar') expect(markup).toContain('"linear"')
  })

  it('gives billing its own two colours, apart from the sources', () => {
    const sources = Object.values(sourceChart(WEEK).marks.light)
    const billing = billingChart(WEEK).marks.light

    expect(billing.series1).not.toBe(billing.series2)
    expect(sources).not.toContain(billing.series1)
    expect(sources).not.toContain(billing.series2)
  })
})

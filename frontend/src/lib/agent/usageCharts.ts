/**
 * The Usage page's charts as the dashboard library draws them, each with the
 * rows its table view shows and the colour of each series.
 *
 * A colour has one job on the page: each source keeps its colour in every week
 * (a source with no usage is left out, and the rest keep theirs), and the two
 * billing series have colours of their own. The palettes passed the dataviz
 * validator in light (on white) and dark (on the dark card and the analyzer
 * surface); orange takes a darker step in dark, where the library's is too light.
 * Not recorded is the library's muted grey, the colour of "other".
 */

import type { UsageDay, UsageSource, UsageWeek } from '@/api/agentUsage'
import { formatCost, formatTokens } from '@/components/agent/UsageBadge'
import type { ChartMarks, DashboardTheme } from './dashboardTheme'
import type { Stacked } from './dataView'

interface Mark {
  light: string
  dark: string
}

export const SOURCE_ORDER: readonly UsageSource[] = ['you', 'routine', 'chat_app', 'bot', 'unknown']

export const SOURCE_LABELS: Record<UsageSource, string> = {
  you: 'You',
  routine: 'Routines',
  chat_app: 'Chat apps',
  bot: 'Bots',
  unknown: 'Not recorded',
}

const SOURCE_MARKS: Record<UsageSource, Mark> = {
  you: { light: '#6155e8', dark: '#7b72f2' },
  routine: { light: '#16b76f', dark: '#16b76f' },
  chat_app: { light: '#ff8000', dark: '#f07800' },
  bot: { light: '#df507b', dark: '#df507b' },
  unknown: { light: '#b4b4b4', dark: 'rgba(250, 250, 250, 0.3)' },
}

export const BILLED = 'Billed per token'
export const ON_YOUR_PLAN = 'On your plan'

const BILLING_MARKS: readonly Mark[] = [
  { light: '#3894ff', dark: '#3894ff' },
  { light: '#a0522d', dark: '#b8693a' },
]

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'] as const

/** A day as the charts name it, such as `Mon 14`. */
export function dayLabel(day: string): string {
  const date = new Date(`${day}T00:00:00Z`)
  return `${WEEKDAYS[date.getUTCDay()]} ${date.getUTCDate()}`
}

function marksOf(marks: readonly Mark[]): ChartMarks {
  const theme = (mode: keyof Mark): DashboardTheme =>
    Object.fromEntries(marks.map((mark, index) => [`series${index + 1}`, mark[mode]]))
  return { light: theme('light'), dark: theme('dark') }
}

/** A chart's figures as its table view shows them, written as the page writes them. */
export interface UsageTable {
  columns: string[]
  rows: string[][]
}

export interface UsageChart {
  chart: Stacked
  table: UsageTable
  marks: ChartMarks
}

/** The sources that used anything this week, in their fixed order. */
export function usedSources(week: UsageWeek): UsageSource[] {
  return SOURCE_ORDER.filter((source) => week.days.some((day) => (day.by_source[source] ?? 0) > 0))
}

function tokensOf(day: UsageDay, source: UsageSource): number {
  return day.by_source[source] ?? 0
}

/** Each day's tokens as a bar, stacked by who started the work. */
export function sourceChart(week: UsageWeek): UsageChart {
  const sources = usedSources(week)
  const labels = week.days.map((day) => dayLabel(day.date))
  return {
    chart: {
      view: 'stacked_bars',
      labels,
      format: 'count',
      type: 'bar',
      stacked: true,
      series: sources.map((source) => ({
        name: SOURCE_LABELS[source],
        values: week.days.map((day) => tokensOf(day, source)),
      })),
    },
    table: {
      columns: ['Day', ...sources.map((source) => SOURCE_LABELS[source])],
      rows: week.days.map((day, index) => [
        labels[index],
        ...sources.map((source) => formatTokens(tokensOf(day, source))),
      ]),
    },
    marks: marksOf(sources.map((source) => SOURCE_MARKS[source])),
  }
}

/**
 * Each day's tokens as a stacked area: billed per token, and on the trader's plan.
 * Straight between days, because the library's smoothed curve overshoots between a busy
 * day and a quiet one, drawing the upper layer below the lower and plan usage that was
 * never spent.
 */
export function billingChart(week: UsageWeek): UsageChart {
  const labels = week.days.map((day) => dayLabel(day.date))
  return {
    chart: {
      view: 'stacked_bars',
      labels,
      format: 'count',
      type: 'area',
      stacked: true,
      curve: 'linear',
      series: [
        { name: BILLED, values: week.days.map((day) => day.billed_tokens) },
        { name: ON_YOUR_PLAN, values: week.days.map((day) => day.plan_tokens) },
      ],
    },
    table: {
      columns: ['Day', BILLED, ON_YOUR_PLAN, 'API spend'],
      rows: week.days.map((day, index) => [
        labels[index],
        formatTokens(day.billed_tokens),
        formatTokens(day.plan_tokens),
        formatCost(day.cost_usd),
      ]),
    },
    marks: marksOf(BILLING_MARKS),
  }
}

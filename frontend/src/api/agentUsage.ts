import { type AgentUsageMonth, agentQueryKeys } from './agent'
import { webClient } from './client'

/** Who or what started the work a ledger row records; `unknown` is a row from before sources were kept. */
export type UsageSource = 'you' | 'routine' | 'chat_app' | 'bot' | 'unknown'

/** What some ledger rows add up to. Plan tokens are a ChatGPT plan's or an engine's: no per-token cost. */
export interface UsageFigures {
  tokens: number
  billed_tokens: number
  plan_tokens: number
  /** What billed usage with a known price cost, in US dollars. */
  cost_usd: number
  /** Billed rows whose model has no published price, missing from `cost_usd`. */
  unpriced: number
  runs: number
}

export interface UsageDay {
  /** `YYYY-MM-DD`, an IST day. */
  date: string
  /** Tokens by source, only the sources that used any. */
  by_source: Partial<Record<UsageSource, number>>
  billed_tokens: number
  plan_tokens: number
  cost_usd: number
}

export interface UsageSourceLine extends UsageFigures {
  source: UsageSource
  label: string
}

export interface UsageBotLine extends UsageFigures {
  /** `builtin`, `bot:<id>` or `engine_tests`. */
  key: string
  name: string
}

/** One IST week (Monday to Sunday) of the usage ledger, from `GET /agent/api/usage/week`. */
export interface UsageWeek {
  weeks_ago: number
  start: string
  end: string
  /** Such as `14 to 20 Dec 2026`. */
  label: string
  days: UsageDay[]
  /** The four sources in a fixed order, then `unknown` when any row has no source. */
  sources: UsageSourceLine[]
  /** Each bot that used anything, largest first. */
  bots: UsageBotLine[]
  total: UsageFigures
  /** The IST month the week was read in. */
  month: AgentUsageMonth
}

export const usageWeekKey = (weeksAgo: number) =>
  [...agentQueryKeys.usage(), 'week', weeksAgo] as const

export async function getUsageWeek(weeksAgo: number): Promise<UsageWeek> {
  const response = await webClient.get<{ data: UsageWeek }>('/agent/api/usage/week', {
    params: { weeks_ago: weeksAgo },
  })
  return response.data.data
}

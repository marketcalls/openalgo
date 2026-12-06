/**
 * The monthly limit on what API models billed per token may spend, with this
 * month's spend beside it. ChatGPT plan models and engines are paid for by a
 * subscription, so they are not counted and keep answering at the limit.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  getSettings,
  getUsage,
  updateSettings,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { SettingsItem } from './SettingsList'
import type { RowStatus } from './settingsStatus'

export const SPEND_LIMIT_TITLE = 'Monthly spend limit'

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })

/**
 * What the row says about the limit and this month's spend.
 *
 * @param limit - The stored limit in dollars; zero is no limit.
 * @param spent - This month's metered spend, or undefined before it is read.
 */
export function spendStatus(limit: number, spent: number | undefined): RowStatus {
  if (limit <= 0) {
    return {
      tone: null,
      text: spent === undefined ? 'Off' : `Off. ${usd.format(spent)} spent this month`,
    }
  }
  if (spent === undefined) return { tone: null, text: `${usd.format(limit)} a month` }
  return {
    tone: spent >= limit ? 'attention' : 'ready',
    text: `${usd.format(spent)} of ${usd.format(limit)} this month`,
  }
}

/**
 * The limit an input holds, as the server takes it, or null when it is not one.
 *
 * @param text - What the operator typed; empty is no limit.
 */
function limitOf(text: string): string | null {
  const trimmed = text.trim()
  if (trimmed === '') return '0'
  const value = Number(trimmed)
  return Number.isFinite(value) && value >= 0 ? trimmed : null
}

export function SpendLimitRow() {
  const queryClient = useQueryClient()
  const inputId = useId()
  const [draft, setDraft] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const settings = useQuery({ queryKey: agentQueryKeys.settings(), queryFn: getSettings })
  const usage = useQuery({ queryKey: agentQueryKeys.usage(), queryFn: getUsage, staleTime: 30_000 })

  const save = useMutation({
    mutationFn: (limit: string) => updateSettings({ monthly_spend_limit_usd: limit }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      setDraft(null)
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
    },
    onError: (cause) =>
      setError(agentErrorMessage(cause, 'Could not save the monthly spend limit')),
  })

  const unread = settings.isError
    ? agentErrorMessage(settings.error, 'Could not read the monthly spend limit')
    : null
  const stored = settings.data?.data.monthly_spend_limit_usd ?? '0'
  const limit = Number(stored) || 0
  const value = draft ?? (limit > 0 ? stored : '')
  const next = limitOf(value)
  const changed = draft !== null && next !== null && Number(next) !== limit
  const busy = settings.isLoading || settings.isError || save.isPending
  const unpriced = usage.data?.unpriced ?? 0
  const shown =
    error ?? unread ?? (draft !== null && next === null ? 'Enter an amount of 0 or more.' : null)

  return (
    <div>
      <SettingsItem
        title={SPEND_LIMIT_TITLE}
        status={
          unread ? { tone: null, text: 'Unknown' } : spendStatus(limit, usage.data?.spent_usd)
        }
      />
      <form
        className="flex flex-col gap-2 px-4 pb-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (changed && next !== null) save.mutate(next)
        }}
      >
        <Label htmlFor={inputId} className="sr-only">
          {SPEND_LIMIT_TITLE} in US dollars
        </Label>
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground" aria-hidden="true">
            $
          </span>
          <Input
            id={inputId}
            type="number"
            inputMode="decimal"
            min={0}
            step={0.01}
            placeholder="No limit"
            value={value}
            disabled={busy}
            onChange={(event) => setDraft(event.target.value)}
            className="w-36"
          />
          <Button type="submit" size="sm" variant="outline" disabled={busy || !changed}>
            Save
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          API models billed per token stop taking new messages once this month's spend reaches the
          limit; an answer already running finishes. ChatGPT plan models and engines are not counted
          and keep answering. Leave it empty for no limit. Months follow India time.
        </p>
        {unpriced > 0 ? (
          <p className="text-xs text-muted-foreground">
            {unpriced === 1 ? 'One answer' : `${unpriced} answers`} this month used a model with no
            published price, so {unpriced === 1 ? 'it is' : 'they are'} not counted.
          </p>
        ) : null}
        {shown ? (
          <p role="alert" className="text-sm text-destructive">
            {shown}
          </p>
        ) : null}
      </form>
    </div>
  )
}

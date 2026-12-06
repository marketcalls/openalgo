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
import { type RowStatus, spendStatus } from './settingsStatus'

export const SPEND_LIMIT_TITLE = 'Monthly spend limit'

const UNKNOWN: RowStatus = { tone: null, text: 'Unknown' }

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

/**
 * What the box shows, and what Save would store, from the stored limit and the edit.
 *
 * @param stored - The stored limit, a decimal string; zero is no limit.
 * @param draft - What the operator has typed, or null before they type.
 */
function formOf(stored: string, draft: string | null) {
  const limit = Number(stored) || 0
  const value = draft ?? (limit > 0 ? stored : '')
  const parsed = limitOf(value)
  return {
    limit,
    value,
    toSave: parsed !== null && Number(parsed) !== limit ? parsed : null,
    invalid: draft !== null && parsed === null,
  }
}

function useSaveSpendLimit(onSaved: () => void) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (limit: string) => updateSettings({ monthly_spend_limit_usd: limit }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      onSaved()
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
    },
    onError: (cause) =>
      setError(agentErrorMessage(cause, 'Could not save the monthly spend limit')),
  })
  return { save, error }
}

function useSpendLimit() {
  const [draft, setDraft] = useState<string | null>(null)
  const settings = useQuery({ queryKey: agentQueryKeys.settings(), queryFn: getSettings })
  const usage = useQuery({ queryKey: agentQueryKeys.usage(), queryFn: getUsage, staleTime: 30_000 })
  const { save, error } = useSaveSpendLimit(() => setDraft(null))
  const form = formOf(settings.data?.data.monthly_spend_limit_usd ?? '0', draft)
  const unread = settings.isError
    ? agentErrorMessage(settings.error, 'Could not read the monthly spend limit')
    : null
  return {
    value: form.value,
    setDraft,
    submit: () => {
      if (form.toSave !== null) save.mutate(form.toSave)
    },
    changed: form.toSave !== null,
    busy: settings.isLoading || settings.isError || save.isPending,
    status: unread ? UNKNOWN : spendStatus(form.limit, usage.data?.spent_usd),
    unpriced: usage.data?.unpriced ?? 0,
    problem: error ?? unread ?? (form.invalid ? 'Enter an amount of 0 or more.' : null),
  }
}

function UnpricedNote({ count }: { count: number }) {
  if (count <= 0) return null
  const one = count === 1
  return (
    <p className="text-xs text-muted-foreground">
      {one ? 'One answer' : `${count} answers`} this month used a model with no published price, so{' '}
      {one ? 'it is' : 'they are'} not counted.
    </p>
  )
}

export function SpendLimitRow() {
  const inputId = useId()
  const limit = useSpendLimit()

  return (
    <div>
      <SettingsItem title={SPEND_LIMIT_TITLE} status={limit.status} />
      <form
        className="flex flex-col gap-2 px-4 pb-4"
        onSubmit={(event) => {
          event.preventDefault()
          limit.submit()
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
            value={limit.value}
            disabled={limit.busy}
            onChange={(event) => limit.setDraft(event.target.value)}
            className="w-36"
          />
          <Button type="submit" size="sm" variant="outline" disabled={limit.busy || !limit.changed}>
            Save
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          API models billed per token stop taking new messages once this month's spend reaches the
          limit; an answer already running finishes. ChatGPT plan models and engines are not counted
          and keep answering. Leave it empty for no limit. Months follow India time.
        </p>
        <UnpricedNote count={limit.unpriced} />
        {limit.problem ? (
          <p role="alert" className="text-sm text-destructive">
            {limit.problem}
          </p>
        ) : null}
      </form>
    </div>
  )
}

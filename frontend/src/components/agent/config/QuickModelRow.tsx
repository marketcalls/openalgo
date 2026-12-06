/**
 * The quick model switch. A short message with nothing to act on goes to a
 * faster model of the same provider, when the operator has one; anything that
 * could place an order stays on the model they chose, and a routed answer is
 * offered no order tools.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { agentErrorMessage, agentQueryKeys, getSettings, updateSettings } from '@/api/agent'
import { Switch } from '@/components/ui/switch'
import { SettingsItem } from './SettingsList'

export const QUICK_MODEL_TITLE = 'Quick model for simple questions'

export function QuickModelRow() {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
  })

  const save = useMutation({
    mutationFn: (enabled: boolean) => updateSettings({ quick_model: enabled }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
    },
    onError: (cause) =>
      setError(agentErrorMessage(cause, 'Could not change the quick model setting')),
  })

  const unread = settings.isError
    ? agentErrorMessage(settings.error, 'Could not read the quick model setting')
    : null
  const enabled = settings.data?.data.quick_model ?? false
  const busy = settings.isLoading || settings.isError || save.isPending
  const shown = error ?? unread

  return (
    <div>
      <SettingsItem
        title={QUICK_MODEL_TITLE}
        status={{ tone: null, text: unread ? 'Unknown' : enabled ? 'On' : 'Off' }}
        control={
          <Switch
            checked={enabled}
            disabled={busy}
            onCheckedChange={(next) => save.mutate(next)}
            aria-label={QUICK_MODEL_TITLE}
          />
        }
      />
      <p className="px-4 pb-4 text-xs text-muted-foreground">
        A short question with nothing to act on goes to a smaller, faster model from the same
        provider, such as Haiku or a mini model, when you have one. Anything that could place an
        order stays on the model you chose.
      </p>
      {shown ? (
        <p role="alert" className="px-4 pb-4 text-sm text-destructive">
          {shown}
        </p>
      ) : null}
    </div>
  )
}

/**
 * A settings row for one on-off agent setting: its title, On or Off, the
 * switch, a line on what it does, and why it could not be read or changed.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useState } from 'react'
import {
  type AgentSettings,
  agentErrorMessage,
  agentQueryKeys,
  getSettings,
  updateSettings,
} from '@/api/agent'
import { Switch } from '@/components/ui/switch'
import { SettingsItem } from './SettingsList'

type SwitchSetting = {
  [Key in keyof AgentSettings]: AgentSettings[Key] extends boolean ? Key : never
}[keyof AgentSettings]

export interface SettingSwitchRowProps {
  setting: SwitchSetting
  title: string
  /** Names the setting in a failure, as in "Could not change the {noun}". */
  noun: string
  /** What the switch reads while the reply does not carry the setting. */
  fallback?: boolean
  /** The setting was changed: read again what the server answers from it. */
  onSaved?: () => void
  children: ReactNode
}

export function SettingSwitchRow({
  setting,
  title,
  noun,
  fallback = false,
  onSaved,
  children,
}: SettingSwitchRowProps) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
  })

  const save = useMutation({
    mutationFn: (enabled: boolean) => updateSettings({ [setting]: enabled }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
      onSaved?.()
    },
    onError: (cause) => setError(agentErrorMessage(cause, `Could not change the ${noun}`)),
  })

  const unread = settings.isError
    ? agentErrorMessage(settings.error, `Could not read the ${noun}`)
    : null
  const enabled = settings.data?.data[setting] ?? fallback
  const busy = settings.isLoading || settings.isError || save.isPending
  const shown = error ?? unread

  return (
    <div>
      <SettingsItem
        title={title}
        status={{ tone: null, text: unread ? 'Unknown' : enabled ? 'On' : 'Off' }}
        control={
          <Switch
            checked={enabled}
            disabled={busy}
            onCheckedChange={(next) => save.mutate(next)}
            aria-label={title}
          />
        }
      />
      <p className="px-4 pb-4 text-xs text-muted-foreground">{children}</p>
      {shown ? (
        <p role="alert" className="px-4 pb-4 text-sm text-loss">
          {shown}
        </p>
      ) : null}
    </div>
  )
}

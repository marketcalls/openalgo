/**
 * What Enter does with a message sent while a bot works: steer it into the
 * running turn (the default) or queue it for after. Ctrl or Cmd with Enter does
 * the other, and the menu beside Send offers both and Stop and send.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { agentErrorMessage, agentQueryKeys, getSettings, updateSettings } from '@/api/agent'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  alternateSendLabel,
  FOLLOW_UP_LABELS,
  type FollowUpDefault,
  parseFollowUpDefault,
} from '@/lib/agent/followUp'
import { SettingsItem } from './SettingsList'

export const FOLLOW_UP_DEFAULT_TITLE = 'Sending while a bot works'

const CHOICES: { value: FollowUpDefault; label: string }[] = [
  { value: 'steer', label: 'Steer into the running turn' },
  { value: 'queue', label: 'Queue for after it' },
]

export function FollowUpDefaultRow() {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const settings = useQuery({ queryKey: agentQueryKeys.settings(), queryFn: getSettings })

  const save = useMutation({
    mutationFn: (chosen: FollowUpDefault) => updateSettings({ follow_up_default: chosen }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
    },
    onError: (cause) => setError(agentErrorMessage(cause, 'Could not change what Enter does')),
  })

  const unread = settings.isError
    ? agentErrorMessage(settings.error, 'Could not read what Enter does')
    : null
  const chosen = parseFollowUpDefault(settings.data?.data.follow_up_default)
  const busy = settings.isLoading || settings.isError || save.isPending
  const shown = error ?? unread
  const other = chosen === 'steer' ? 'queue' : 'steer'

  return (
    <div>
      <SettingsItem
        title={FOLLOW_UP_DEFAULT_TITLE}
        status={{
          tone: null,
          text: unread ? 'Unknown' : `Enter: ${FOLLOW_UP_LABELS[chosen]}`,
        }}
        control={
          <Select
            value={chosen}
            disabled={busy}
            onValueChange={(next) => save.mutate(parseFollowUpDefault(next))}
          >
            <SelectTrigger className="w-56 max-w-full" aria-label={FOLLOW_UP_DEFAULT_TITLE}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {CHOICES.map((choice) => (
                <SelectItem key={choice.value} value={choice.value}>
                  {choice.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        }
      />
      <p className="px-4 pb-4 text-xs text-muted-foreground">
        What Enter does with a message you send while a bot is answering. Steer adds it to the
        answer being written, which changes what the bot does next; Queue sends it as its own turn
        once the answer ends. {alternateSendLabel()} does {FOLLOW_UP_LABELS[other]} instead, and the
        menu beside Send also offers Stop and send. A message never answers an approval or a
        question the bot is waiting on.
      </p>
      {shown ? (
        <p role="alert" className="px-4 pb-4 text-sm text-destructive">
          {shown}
        </p>
      ) : null}
    </div>
  )
}

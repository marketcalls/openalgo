/**
 * The backup model. When Claude Code or Codex has reached its plan's usage
 * limit, or is signed out, the chosen API model answers the message in the same
 * chat instead, with no order tools; the next message tries the engine again.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  getSettings,
  listModels,
  updateSettings,
} from '@/api/agent'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { SettingsItem } from './SettingsList'
import { backupChoices, backupStatus } from './settingsStatus'

export const BACKUP_MODEL_TITLE = 'Backup model for engines'

const OFF = '0'

export function BackupModelRow() {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const settings = useQuery({ queryKey: agentQueryKeys.settings(), queryFn: getSettings })
  const models = useQuery({ queryKey: agentQueryKeys.models(), queryFn: listModels })

  const save = useMutation({
    mutationFn: (chosen: number) => updateSettings({ backup_model_id: chosen }),
    onMutate: () => setError(null),
    onSuccess: (data) => {
      queryClient.setQueryData(agentQueryKeys.settings(), (previous: unknown) =>
        previous && typeof previous === 'object'
          ? { ...(previous as Record<string, unknown>), data }
          : previous
      )
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
    },
    onError: (cause) => setError(agentErrorMessage(cause, 'Could not change the backup model')),
  })

  const unread = settings.isError
    ? agentErrorMessage(settings.error, 'Could not read the backup model setting')
    : null
  const chosen = settings.data?.data.backup_model_id ?? 0
  const choices = backupChoices(models.data)
  const listed = choices.some((model) => model.id === chosen)
  const busy = settings.isLoading || settings.isError || save.isPending
  const shown = error ?? unread

  return (
    <div>
      <SettingsItem
        title={BACKUP_MODEL_TITLE}
        status={unread ? { tone: null, text: 'Unknown' } : backupStatus(chosen, models.data)}
        control={
          <Select
            value={listed ? String(chosen) : OFF}
            disabled={busy}
            onValueChange={(next) => save.mutate(Number(next))}
          >
            <SelectTrigger className="w-56 max-w-full" aria-label={BACKUP_MODEL_TITLE}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={OFF}>Off</SelectItem>
              {choices.map((model) => (
                <SelectItem key={model.id} value={String(model.id)}>
                  {model.display_name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        }
      />
      <p className="px-4 pb-4 text-xs text-muted-foreground">
        When Claude Code or Codex has reached its plan's usage limit, or is signed out, this model
        answers your message in the same chat instead. It reads the chat so far and cannot place
        orders. Your next message tries the engine again, and the engine is told what this model
        answered.
      </p>
      {shown ? (
        <p role="alert" className="px-4 pb-4 text-sm text-destructive">
          {shown}
        </p>
      ) : null}
    </div>
  )
}

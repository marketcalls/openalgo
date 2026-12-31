import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { agentErrorMessage } from '@/api/agent'
import {
  type CommandBotRef,
  type CommandSettingsChange,
  commandQueryKeys,
  getCommandSettings,
  putCommandSettings,
} from '@/api/agentCommands'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { LevelPicker } from './CommandsPage'

interface ApprovalsPageProps {
  bot: CommandBotRef
}

/** A bot's approval level: what its tools, connector tools and commands may do without asking. */
export function ApprovalsPage({ bot }: ApprovalsPageProps) {
  const client = useQueryClient()
  const settings = useQuery({
    queryKey: commandQueryKeys.settings(bot),
    queryFn: () => getCommandSettings(bot),
  })
  const save = useMutation({
    mutationFn: (change: CommandSettingsChange) => putCommandSettings(bot, change),
    onSuccess: (next) => {
      client.setQueryData(commandQueryKeys.settings(bot), next)
      void client.invalidateQueries({ queryKey: commandQueryKeys.chats() })
    },
  })
  if (settings.isError) {
    return (
      <p role="alert" className="mx-1 text-[13px] text-destructive">
        {agentErrorMessage(settings.error, 'Could not read the approval level')}
      </p>
    )
  }
  if (!settings.data) return null
  const shown = settings.data
  return (
    <div data-approvals-page>
      {save.error ? (
        <p role="alert" className="mx-1 mb-2 text-[12px] text-destructive">
          {agentErrorMessage(save.error, 'Could not save that change')}
        </p>
      ) : null}
      {shown.set_before_levels ? (
        <p className="mx-1 mb-2 text-[13px] leading-[1.45] text-muted-foreground" data-set-before>
          Set before approval levels: {shown.approval_label}. Choose a level to use it for every
          tool.
        </p>
      ) : null}
      <LevelPicker
        settings={shown}
        title="Approval level"
        note="Every new chat with this bot starts here. A chat can choose its own level in its composer, even while the bot works."
        everyTool
        disabled={save.isPending}
        onPick={(change) => save.mutate(change)}
      />
      <Alert role="note" className="mt-3" data-orders-kept>
        <ShieldCheck aria-hidden />
        <AlertDescription className="text-[13px] leading-[1.45]">
          {shown.orders_kept}
        </AlertDescription>
      </Alert>
    </div>
  )
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, SquareTerminal } from 'lucide-react'
import { useState } from 'react'
import {
  type ChatCommandLevel as ChatLevel,
  commandQueryKeys,
  getChatCommandLevel,
  putChatCommandLevel,
} from '@/api/agentCommands'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { COMMAND_LEVELS, type CommandLevel, isCommandLevel, levelLabel } from '@/lib/agent/commands'
import { FullAccessConfirm } from './FullAccessConfirm'

const FOLLOWS = 'bot'

interface ChatCommandLevelProps {
  conversationId: number | null
  disabled?: boolean
}

/** This chat's command level, shown only where its bot runs commands; it follows the bot until changed. */
export function ChatCommandLevel({ conversationId, disabled }: ChatCommandLevelProps) {
  const client = useQueryClient()
  const key = commandQueryKeys.chat(conversationId ?? 0)
  const level = useQuery({
    queryKey: key,
    queryFn: () => getChatCommandLevel(conversationId ?? 0),
    enabled: conversationId !== null,
    staleTime: 15_000,
  })
  const save = useMutation({
    mutationFn: (next: CommandLevel | null) => putChatCommandLevel(conversationId ?? 0, next),
    onSuccess: (_done, next) =>
      client.setQueryData<ChatLevel>(key, (was) => (was ? { ...was, command_level: next } : was)),
  })
  const [confirming, setConfirming] = useState(false)
  const shown = level.data
  if (conversationId === null || !shown?.bot_on) return null
  const current = shown.command_level ?? shown.bot_level
  const pick = (next: string) =>
    next === 'full' && shown.confirm_full
      ? setConfirming(true)
      : save.mutate(isCommandLevel(next) ? next : null)
  return (
    <>
      <FullAccessConfirm
        sentence={confirming ? shown.confirm_full : null}
        onConfirm={() => save.mutate('full')}
        onCancel={() => setConfirming(false)}
      />
      <DropdownMenu>
        <DropdownMenuTrigger
          disabled={disabled || save.isPending}
          aria-label={`Commands in this chat: ${levelLabel(current)}. Change`}
          className="group flex h-7 min-w-0 items-center gap-1 rounded-md px-1.5 text-[13px] text-muted-foreground hover:bg-foreground/[0.05] disabled:opacity-50"
        >
          <SquareTerminal size={14} aria-hidden className="shrink-0" />
          <span className="truncate">{levelLabel(current)}</span>
          <ChevronDown
            size={14}
            aria-hidden
            className="chevron-turn shrink-0 opacity-60 group-data-[state=open]:rotate-180"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64">
          <DropdownMenuRadioGroup value={shown.command_level ?? FOLLOWS} onValueChange={pick}>
            <DropdownMenuRadioItem value={FOLLOWS} className="items-start">
              <span className="flex flex-col">
                <span className="text-[13px]">As the bot</span>
                <span className="text-[12px] text-muted-foreground">
                  {levelLabel(shown.bot_level)}
                </span>
              </span>
            </DropdownMenuRadioItem>
            {COMMAND_LEVELS.map((item) => (
              <DropdownMenuRadioItem key={item} value={item} className="text-[13px]">
                {levelLabel(item)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  )
}

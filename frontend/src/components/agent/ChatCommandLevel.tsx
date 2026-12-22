import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ShieldCheck } from 'lucide-react'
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
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { COMMAND_LEVELS, type CommandLevel, isCommandLevel, levelLabel } from '@/lib/agent/commands'
import { FullAccessConfirm } from './FullAccessConfirm'

const FOLLOWS = 'bot'
const ORDERS_KEPT = 'Orders keep their own approval at every level.'

interface ChatCommandLevelProps {
  conversationId: number | null
  disabled?: boolean
}

/** This chat's approval level for every tool; it follows the bot until changed, and a
 *  change while the bot works applies to its next call. */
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
    mutationFn: ({ next, confirmed }: { next: CommandLevel | null; confirmed: boolean }) =>
      putChatCommandLevel(conversationId ?? 0, next, confirmed),
    onSuccess: (_done, { next }) => {
      client.setQueryData<ChatLevel>(key, (was) =>
        was
          ? {
              ...was,
              level: next,
              command_level: next,
              label: next === null ? was.bot_label : levelLabel(next),
            }
          : was
      )
      void client.invalidateQueries({ queryKey: key })
    },
  })
  const [confirming, setConfirming] = useState(false)
  const shown = level.data
  if (conversationId === null || !shown) return null
  const current = shown.label || levelLabel(shown.level ?? shown.bot_level)
  const pick = (next: string) =>
    next === 'full' && shown.full_access_confirmation
      ? setConfirming(true)
      : save.mutate({ next: isCommandLevel(next) ? next : null, confirmed: false })
  return (
    <>
      <FullAccessConfirm
        sentence={confirming ? shown.full_access_confirmation : null}
        onConfirm={() => save.mutate({ next: 'full', confirmed: true })}
        onCancel={() => setConfirming(false)}
      />
      <DropdownMenu>
        <DropdownMenuTrigger
          disabled={disabled || save.isPending}
          aria-label={`Approval level in this chat: ${current}. Change`}
          className="group flex h-7 min-w-0 items-center gap-1 rounded-md px-1.5 text-[13px] text-text-2 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:opacity-50 data-[state=open]:bg-pressed pointer-coarse:h-9"
        >
          <ShieldCheck size={14} aria-hidden className="shrink-0" />
          <span className="truncate">{current}</span>
          <ChevronDown
            size={14}
            aria-hidden
            className="chevron-turn shrink-0 opacity-60 group-data-[state=open]:rotate-180"
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64">
          <DropdownMenuLabel className="text-xs font-normal text-text-3">
            Approval level in this chat
          </DropdownMenuLabel>
          <DropdownMenuRadioGroup value={shown.level ?? FOLLOWS} onValueChange={pick}>
            <DropdownMenuRadioItem value={FOLLOWS} className="items-start">
              <span className="flex flex-col">
                <span className="text-[13px]">As the bot</span>
                <span className="text-xs text-text-3">
                  {shown.bot_label || levelLabel(shown.bot_level)}
                </span>
              </span>
            </DropdownMenuRadioItem>
            {COMMAND_LEVELS.map((item) => (
              <DropdownMenuRadioItem key={item} value={item} className="text-[13px]">
                {levelLabel(item)}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <p className="px-2 pt-1 pb-1.5 text-xs leading-[1.35] text-text-3">{ORDERS_KEPT}</p>
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  )
}

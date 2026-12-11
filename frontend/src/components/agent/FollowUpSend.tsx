/**
 * The composer's send controls while the bot works.
 *
 * Send does what Enter does and a Ctrl or Cmd click does the other one; the
 * menu beside it lists every way the message can meet the running turn, with
 * the key for each. Stop ends the turn on the server.
 */

import { ChevronUp, Clock, CornerDownRight, RotateCcw, Send, Square } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  alternateSendLabel,
  FOLLOW_UP_LABELS,
  type FollowUp,
  followUpHint,
  followUpSendLabel,
  isAlternateSend,
} from '@/lib/agent/followUp'

const FOLLOW_UP_ICON = { steer: CornerDownRight, queue: Clock, restart: RotateCcw } as const

interface FollowUpSendProps {
  /** What Enter does first, then the other one where the turn can be steered, then restart. */
  choices: readonly FollowUp[]
  botName: string
  /** There is a message to send. */
  canSend: boolean
  onSend: (choice: FollowUp) => void
  onStop: () => void
}

export function FollowUpSend({ choices, botName, canSend, onSend, onStop }: FollowUpSendProps) {
  const [first, second] = choices
  const alternate = second !== 'restart' ? second : undefined
  const waits = first === 'queue'
  const label = followUpSendLabel(first, botName)
  const altKey = alternateSendLabel()
  return (
    <div className="flex shrink-0 items-center gap-1">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            className="w-5"
            disabled={!canSend}
            aria-label="Ways to send while the bot works"
            title="Ways to send while the bot works"
          >
            <ChevronUp className="h-3.5 w-3.5" aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" side="top" className="min-w-[17rem]">
          {choices.map((choice, index) => {
            const Icon = FOLLOW_UP_ICON[choice]
            const key = index === 0 ? 'Enter' : choice === alternate ? altKey : null
            return (
              <DropdownMenuItem key={choice} className="text-xs" onSelect={() => onSend(choice)}>
                <Icon className="h-3.5 w-3.5" aria-hidden />
                <span className="flex min-w-0 flex-col">
                  <span>{FOLLOW_UP_LABELS[choice]}</span>
                  <span className="text-[11px] text-muted-foreground">{followUpHint(choice)}</span>
                </span>
                {key ? <DropdownMenuShortcut>{key}</DropdownMenuShortcut> : null}
              </DropdownMenuItem>
            )
          })}
        </DropdownMenuContent>
      </DropdownMenu>
      <Button
        type="button"
        size="icon-sm"
        variant={waits ? 'secondary' : 'default'}
        disabled={!canSend}
        onClick={(event) => onSend(alternate && isAlternateSend(event) ? alternate : first)}
        aria-label={label}
        title={alternate ? `${label}. ${altKey}: ${FOLLOW_UP_LABELS[alternate]}` : label}
      >
        {waits ? (
          <Clock className="h-3.5 w-3.5" aria-hidden />
        ) : (
          <Send className="h-3.5 w-3.5" aria-hidden />
        )}
      </Button>
      <Button
        type="button"
        size="icon-sm"
        variant="outline"
        onClick={onStop}
        aria-label="Stop the running turn"
        title="Stop"
      >
        <Square className="h-3.5 w-3.5 fill-current" aria-hidden />
      </Button>
    </div>
  )
}

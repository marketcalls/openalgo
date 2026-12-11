/**
 * Where a check-back's or a watch's answer also goes, besides this chat: a
 * menu of the alert channels set up now, each ticked when chosen.
 */

import { Send } from 'lucide-react'
import type { ReportChannel } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { alsoSentLine, offeredChannels, toggledChannel } from '@/lib/agent/alsoSend'
import { CHANNEL_LABELS } from '@/lib/agent/automations'

interface AlsoSendMenuProps {
  /** What the menu is for, in its button's name. */
  subject: string
  chosen: readonly ReportChannel[]
  /** The channels set up now. */
  setUp: readonly ReportChannel[]
  onChange: (sendTo: ReportChannel[]) => void
}

export function AlsoSendMenu({ subject, chosen, setUp, onChange }: AlsoSendMenuProps) {
  const offered = offeredChannels(chosen, setUp)
  const ticked = new Set(chosen)
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-7 shrink-0 px-2"
          aria-label={`Also send to: ${subject}`}
          title={alsoSentLine(chosen) || 'Also send to'}
        >
          <Send className="h-3.5 w-3.5" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel className="text-xs">Also send the answer to</DropdownMenuLabel>
        {offered.length === 0 ? (
          <DropdownMenuItem disabled className="text-xs">
            No alert channel is set up. Set one up on the Alerts page.
          </DropdownMenuItem>
        ) : (
          offered.map((channel) => (
            <DropdownMenuCheckboxItem
              key={channel}
              checked={ticked.has(channel)}
              onCheckedChange={(on) => onChange(toggledChannel(chosen, channel, on))}
            >
              {CHANNEL_LABELS[channel]}
            </DropdownMenuCheckboxItem>
          ))
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

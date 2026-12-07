import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  agentErrorMessage,
  agentQueryKeys,
  type ChatChannel,
  listChannels,
  makePairingCode,
  type PairingCode,
  unpairChannel,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { CopyButton } from './CopyButton'
import { SettingsGroup, SettingsItem } from './SettingsList'
import { telegramStatus } from './settingsStatus'
import { useSecondsLeft } from './useSecondsLeft'

/** The chat apps the trader talks to their bots from: Telegram, paired with a one-time code. */
export function ChatAppsGroup() {
  const [open, setOpen] = useState(false)
  const listing = useQuery({ queryKey: agentQueryKeys.channels(), queryFn: listChannels })
  const paired = listing.data?.channels.find((channel) => channel.kind === 'telegram') ?? null

  return (
    <SettingsGroup
      label="Chat apps"
      footnote="Only the account you pair reaches your bots; messages from anyone else are ignored."
    >
      <SettingsItem
        title="Telegram"
        status={telegramStatus(listing.data, listing.isError)}
        action={paired ? 'Manage' : 'Pair'}
        open={open}
        onToggle={() => setOpen((was) => !was)}
      >
        {paired ? (
          <PairedTelegram channel={paired} />
        ) : (
          <PairTelegram running={listing.data?.telegram.running ?? false} />
        )}
      </SettingsItem>
    </SettingsGroup>
  )
}

function PairTelegram({ running }: { running: boolean }) {
  const [code, setCode] = useState<PairingCode | null>(null)
  const make = useMutation({
    mutationFn: () => makePairingCode('telegram'),
    onSuccess: setCode,
  })
  const expiresAt = code ? Date.parse(code.expires_at) / 1000 : null
  const left = useSecondsLeft(expiresAt)

  if (!running) {
    return (
      <p className="text-sm text-muted-foreground">
        Start OpenAlgo's Telegram bot on the{' '}
        <Link to="/telegram" className="underline underline-offset-2">
          Telegram page
        </Link>{' '}
        first: the code is sent to it.
      </p>
    )
  }

  const live = code !== null && left !== null && left > 0
  return (
    <div className="space-y-3">
      {live ? (
        <>
          <p className="font-mono text-2xl tracking-widest" data-testid="pairing-code">
            {code.code}
          </p>
          <p className="text-sm text-muted-foreground">
            Send <span className="font-mono text-foreground">/pair {code.code}</span> to{' '}
            {code.bot_username ? `@${code.bot_username}` : "OpenAlgo's Telegram bot"} in a private
            chat. It works once, and expires in {Math.ceil(left / 60)} min.
          </p>
          <CopyButton text={`/pair ${code.code}`} label="Copy the command" />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {code
            ? 'That code expired. Make a new one.'
            : 'Make a one-time code, then send it to the bot from your Telegram account. Your API key is never typed in Telegram.'}
        </p>
      )}
      {live ? null : (
        <Button type="button" size="sm" onClick={() => make.mutate()} disabled={make.isPending}>
          Make a code
        </Button>
      )}
      {make.isError ? (
        <p role="alert" className="text-sm text-destructive">
          {agentErrorMessage(make.error, 'Could not make a code')}
        </p>
      ) : null}
    </div>
  )
}

function PairedTelegram({ channel }: { channel: ChatChannel }) {
  const queryClient = useQueryClient()
  const unpair = useMutation({
    mutationFn: () => unpairChannel('telegram'),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.channels(), exact: true }),
  })
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {channel.label} talks to your bots from its private chat with OpenAlgo's Telegram bot. Send
        /unpair there, or unpair here.
      </p>
      <Button
        type="button"
        size="sm"
        variant="outline"
        onClick={() => unpair.mutate()}
        disabled={unpair.isPending}
      >
        Unpair
      </Button>
      {unpair.isError ? (
        <p role="alert" className="text-sm text-destructive">
          {agentErrorMessage(unpair.error, 'Could not unpair Telegram')}
        </p>
      ) : null}
    </div>
  )
}

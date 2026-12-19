import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { Link } from 'react-router'
import {
  agentErrorMessage,
  agentQueryKeys,
  type ChannelListing,
  type ChatChannel,
  listChannels,
  makePairingCode,
  type PairingCode,
  setChannelEnabled,
  setChannelTrading,
  turnOnChannel,
  unpairChannel,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { CopyButton } from './CopyButton'
import { SettingsGroup, SettingsItem } from './SettingsList'
import { telegramStatus, whatsappStatus } from './settingsStatus'
import { useSecondsLeft } from './useSecondsLeft'

type Kind = ChatChannel['kind']

export const TELEGRAM_TRADING_LABEL = 'Trade from Telegram'
export const WHATSAPP_TRADING_LABEL = 'Trade from WhatsApp'

const TRADING_LABEL: Record<Kind, string> = {
  telegram: TELEGRAM_TRADING_LABEL,
  whatsapp: WHATSAPP_TRADING_LABEL,
}

const APP_NAME: Record<Kind, string> = { telegram: 'Telegram', whatsapp: 'WhatsApp' }

export const TELEGRAM_ANSWER_LABEL = 'Answer in Telegram'
export const WHATSAPP_ANSWER_LABEL = 'Answer in WhatsApp'

const ANSWER_LABEL: Record<Kind, string> = {
  telegram: TELEGRAM_ANSWER_LABEL,
  whatsapp: WHATSAPP_ANSWER_LABEL,
}

const HOW_TO_APPROVE: Record<Kind, string> = {
  telegram: 'press Approve, in Telegram or here',
  whatsapp: 'reply approve, in WhatsApp or here',
}

const CHANNELS = { queryKey: agentQueryKeys.channels(), exact: true }

/**
 * The chat apps the trader talks to their bots from: Telegram, paired with a
 * one-time code, and WhatsApp, turned on by the trader who linked it.
 */
export function ChatAppsGroup() {
  const [open, setOpen] = useState<Kind | null>(null)
  const listing = useQuery({ queryKey: agentQueryKeys.channels(), queryFn: listChannels })
  const pairedOf = (kind: Kind) =>
    listing.data?.channels.find((channel) => channel.kind === kind) ?? null
  const telegram = pairedOf('telegram')
  const whatsapp = listing.data?.whatsapp.yours ? pairedOf('whatsapp') : null
  const toggle = (kind: Kind) => setOpen((was) => (was === kind ? null : kind))

  return (
    <SettingsGroup
      label="Chat apps"
      footnote="Only the account you pair reaches your bots, and on WhatsApp only your chat with yourself; messages from anyone else are ignored."
    >
      <SettingsItem
        title="Telegram"
        status={telegramStatus(listing.data, listing.isError)}
        action={telegram ? 'Manage' : 'Pair'}
        open={open === 'telegram'}
        onToggle={() => toggle('telegram')}
      >
        {telegram ? (
          <PairedTelegram channel={telegram} />
        ) : (
          <PairTelegram running={listing.data?.telegram.running ?? false} />
        )}
      </SettingsItem>
      <SettingsItem
        title="WhatsApp"
        status={whatsappStatus(listing.data, listing.isError)}
        action={whatsapp ? 'Manage' : 'Turn on'}
        open={open === 'whatsapp'}
        onToggle={() => toggle('whatsapp')}
      >
        {whatsapp ? (
          <WhatsAppOn channel={whatsapp} running={listing.data?.whatsapp.running ?? false} />
        ) : (
          <TurnOnWhatsApp device={listing.data?.whatsapp ?? null} />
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
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(make.error, 'Could not make a code')}
        </p>
      ) : null}
    </div>
  )
}

function PairedTelegram({ channel }: { channel: ChatChannel }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {channel.label} talks to your bots from its private chat with OpenAlgo's Telegram bot. Send
        /unpair there, or unpair here.
      </p>
      <AnswerSwitch kind="telegram" enabled={channel.enabled} />
      <TradingSwitch kind="telegram" trading={channel.trading} />
      <EndButton kind="telegram" label="Unpair" />
    </div>
  )
}

function TurnOnWhatsApp({ device }: { device: ChannelListing['whatsapp'] | null }) {
  const queryClient = useQueryClient()
  const turnOn = useMutation({
    mutationFn: () => turnOnChannel('whatsapp'),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })

  if (!device?.linked) {
    return (
      <p className="text-sm text-muted-foreground">
        Link your WhatsApp on the{' '}
        <Link to="/whatsapp" className="underline underline-offset-2">
          WhatsApp page
        </Link>{' '}
        first. Your bots then answer in your chat with yourself.
      </p>
    )
  }
  if (!device.yours) {
    return (
      <p className="text-sm text-muted-foreground">
        WhatsApp is linked to OpenAlgo by another user. Only the user who linked it can turn it on.
      </p>
    )
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Every message you send yourself in WhatsApp (Message yourself) goes to your bot, and its
        answer comes back there. Your chats with anyone else never reach your bots.
      </p>
      <Button type="button" size="sm" onClick={() => turnOn.mutate()} disabled={turnOn.isPending}>
        Turn on WhatsApp
      </Button>
      {turnOn.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(turnOn.error, 'Could not turn on WhatsApp')}
        </p>
      ) : null}
    </div>
  )
}

function WhatsAppOn({ channel, running }: { channel: ChatChannel; running: boolean }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Messages {channel.label} sends itself go to your bots, and their answers come back there.
        Send /bots there to pick a bot, /new for a new chat and /stop to stop an answer.
      </p>
      {running ? null : (
        <p className="text-sm text-muted-foreground">
          OpenAlgo's WhatsApp bot is stopped, so nothing arrives. Start it on the{' '}
          <Link to="/whatsapp" className="underline underline-offset-2">
            WhatsApp page
          </Link>
          .
        </p>
      )}
      <AnswerSwitch kind="whatsapp" enabled={channel.enabled} />
      <TradingSwitch kind="whatsapp" trading={channel.trading} />
      <EndButton kind="whatsapp" label="Turn off" />
    </div>
  )
}

function EndButton({ kind, label }: { kind: Kind; label: string }) {
  const queryClient = useQueryClient()
  const end = useMutation({
    mutationFn: () => unpairChannel(kind),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })
  return (
    <>
      {/* Unpair and Turn off both end the link to the app, so both are danger-outline. */}
      <Button
        type="button"
        size="sm"
        variant="danger-outline"
        onClick={() => end.mutate()}
        disabled={end.isPending}
      >
        {label}
      </Button>
      {end.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(end.error, `Could not ${label.toLowerCase()} ${APP_NAME[kind]}`)}
        </p>
      ) : null}
    </>
  )
}

/** Pause a linked app without unpairing it: each message then gets one line saying so. */
function AnswerSwitch({ kind, enabled }: { kind: Kind; enabled: boolean }) {
  const id = useId()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (next: boolean) => setChannelEnabled(kind, next),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-3">
        <Switch
          id={id}
          checked={enabled}
          disabled={save.isPending}
          onCheckedChange={(next) => save.mutate(next)}
        />
        <Label htmlFor={id}>{ANSWER_LABEL[kind]}</Label>
      </div>
      <p className="text-xs text-muted-foreground">
        {enabled
          ? `Turn off to pause your bots in ${APP_NAME[kind]} without unpairing. Each message then gets one reply saying the bot is paused.`
          : `Paused: messages from ${APP_NAME[kind]} start nothing, and each gets one reply saying so. Turn on to answer again.`}
      </p>
      {save.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(save.error, `Could not change answering in ${APP_NAME[kind]}`)}
        </p>
      ) : null}
    </div>
  )
}

function TradingSwitch({ kind, trading }: { kind: Kind; trading: boolean }) {
  const id = useId()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (next: boolean) => setChannelTrading(kind, next),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-3">
        <Switch
          id={id}
          checked={trading}
          disabled={save.isPending}
          onCheckedChange={(next) => save.mutate(next)}
        />
        <Label htmlFor={id}>{TRADING_LABEL[kind]}</Label>
      </div>
      <p className="text-xs text-muted-foreground">
        Your bots may then propose orders from {APP_NAME[kind]}, when trading is also on in Trading
        above. Each order still waits for you to {HOW_TO_APPROVE[kind]}.
      </p>
      {save.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(save.error, `Could not change trading from ${APP_NAME[kind]}`)}
        </p>
      ) : null}
    </div>
  )
}

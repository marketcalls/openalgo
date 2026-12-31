import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useId, useState } from 'react'
import {
  agentErrorMessage,
  type ChatAppKind,
  type ChatAppStatus,
  type ChatAppTokens,
  type ChatChannel,
  connectChatApp,
  disconnectChatApp,
  makePairingCode,
  type PairingCode,
  pickDiscordChannel,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { AnswerSwitch, EndButton, TradingSwitch } from './ChatAppSwitches'
import { CopyButton } from './CopyButton'
import { APP_NAME, CHANNELS } from './chatAppNames'
import { useSecondsLeft } from './useSecondsLeft'

/** The app Slack's "Create an app from a manifest" makes: Socket Mode, a direct message tab and /openalgo. */
export const SLACK_MANIFEST = `display_information:
  name: OpenAlgo
features:
  app_home:
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: OpenAlgo
    always_online: true
  slash_commands:
    - command: /openalgo
      description: Talk to your OpenAlgo bots
      usage_hint: help
      should_escape: false
oauth_config:
  scopes:
    bot:
      - chat:write
      - commands
      - files:write
      - im:history
      - users:read
settings:
  event_subscriptions:
    bot_events:
      - message.im
  interactivity:
    is_enabled: true
  socket_mode_enabled: true
`

const DISCORD_CHANNEL_ID = /^\d{15,22}$/

/**
 * Slack or Discord, connected with the trader's own app: the setup guide and
 * tokens until it is connected, then the pairing, its switches and Disconnect.
 */
export function ChatAppConnection({
  kind,
  status,
  paired,
}: {
  kind: ChatAppKind
  status: ChatAppStatus | null
  paired: ChatChannel | null
}) {
  if (!status || status.tokens !== 'set') {
    const unreadable = status?.tokens === 'unreadable'
    const leftOver =
      status?.tokens === 'partial' || status?.running === true || (!unreadable && paired !== null)
    return (
      <div className="space-y-4">
        {unreadable ? (
          <p role="alert" className="text-sm text-loss">
            The saved tokens cannot be read on this install. Disconnect, then connect with them
            again.
          </p>
        ) : null}
        {leftOver ? (
          <p role="alert" className="text-sm text-loss">
            {status?.problem ??
              `Part of an earlier ${APP_NAME[kind]} connection is still here. Press Disconnect to remove it.`}
          </p>
        ) : null}
        {kind === 'slack' ? <SlackGuide /> : <DiscordGuide />}
        <TokenForm kind={kind} />
        {unreadable || leftOver ? <DisconnectButton kind={kind} /> : null}
      </div>
    )
  }
  return (
    <div className="space-y-4">
      <ConnectionLine kind={kind} status={status} />
      {paired ? (
        <Paired kind={kind} channel={paired} />
      ) : (
        <PairWithCode kind={kind} status={status} />
      )}
      {kind === 'discord' ? <DiscordChannel current={status.channel_id} /> : null}
      <DisconnectButton kind={kind} />
    </div>
  )
}

function SlackGuide() {
  return (
    <div className="space-y-2 text-sm text-muted-foreground">
      <p>Slack talks to OpenAlgo over Socket Mode, so this server needs no public address.</p>
      <ol className="list-decimal space-y-1 pl-5">
        <li>
          At api.slack.com/apps choose Create New App, From a manifest, pick your workspace and
          paste the manifest below.
        </li>
        <li>
          Under Basic Information, App-Level Tokens, make a token with the connections:write scope.
          It starts with xapp-.
        </li>
        <li>
          Install the app to your workspace, then copy the Bot User OAuth Token from OAuth and
          Permissions. It starts with xoxb-.
        </li>
      </ol>
      <p>
        The bot reads only its direct messages: scopes chat:write, commands, files:write, im:history
        and users:read.
      </p>
      <CopyButton text={SLACK_MANIFEST} label="Copy the manifest" />
    </div>
  )
}

function DiscordGuide() {
  return (
    <div className="space-y-2 text-sm text-muted-foreground">
      <p>Discord talks to OpenAlgo over its Gateway, so this server needs no public address.</p>
      <ol className="list-decimal space-y-1 pl-5">
        <li>
          At discord.com/developers/applications make a New Application. On its Bot page choose
          Reset Token and copy the token.
        </li>
        <li>
          On its Installation page, add the bot and applications.commands scopes with the Send
          Messages, Read Message History and Attach Files permissions, then open the install link
          and add the bot to a server you are in, so you can send it a direct message.
        </li>
        <li>
          Direct messages need no privileged intent. To be answered in one server channel too, turn
          on Message Content Intent on the Bot page, then pick the channel here.
        </li>
      </ol>
    </div>
  )
}

function TokenForm({ kind }: { kind: ChatAppKind }) {
  const appId = useId()
  const botId = useId()
  const [appToken, setAppToken] = useState('')
  const [botToken, setBotToken] = useState('')
  const queryClient = useQueryClient()
  const connect = useMutation({
    mutationFn: (given: ChatAppTokens) => connectChatApp(given),
    onSuccess: () => {
      setAppToken('')
      setBotToken('')
      return queryClient.invalidateQueries(CHANNELS)
    },
  })
  const ready = botToken.trim() !== '' && (kind === 'discord' || appToken.trim() !== '')
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!ready) return
    connect.mutate(
      kind === 'slack'
        ? { kind, app_token: appToken.trim(), bot_token: botToken.trim() }
        : { kind, bot_token: botToken.trim() }
    )
  }
  return (
    <form className="space-y-3" onSubmit={submit}>
      {kind === 'slack' ? (
        <div className="space-y-1">
          <Label htmlFor={appId}>App-level token</Label>
          <Input
            id={appId}
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="xapp-..."
            value={appToken}
            onChange={(event) => setAppToken(event.target.value)}
          />
        </div>
      ) : null}
      <div className="space-y-1">
        <Label htmlFor={botId}>Bot token</Label>
        <Input
          id={botId}
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder={kind === 'slack' ? 'xoxb-...' : 'The token from the Bot page'}
          value={botToken}
          onChange={(event) => setBotToken(event.target.value)}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        OpenAlgo checks the {kind === 'slack' ? 'tokens' : 'token'} with {APP_NAME[kind]}, then
        seals {kind === 'slack' ? 'them' : 'it'} in the agent vault. It is never shown again.
      </p>
      <Button type="submit" size="sm" disabled={!ready || connect.isPending}>
        Connect {APP_NAME[kind]}
      </Button>
      {connect.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(connect.error, `Could not connect ${APP_NAME[kind]}`)}
        </p>
      ) : null}
    </form>
  )
}

function connectionWords(status: ChatAppStatus): string {
  if (status.connected) return 'Connected as'
  return status.running ? 'Connecting as' : 'Not connected as'
}

function ConnectionLine({ kind, status }: { kind: ChatAppKind; status: ChatAppStatus }) {
  const where = status.workspace ? ` in ${status.workspace}` : ''
  return (
    <div className="space-y-1 text-sm">
      <p className="text-muted-foreground">
        {connectionWords(status)} {status.bot_name ?? 'your bot'}
        {where}.{' '}
        {status.running && !status.connected ? `${APP_NAME[kind]} has not answered yet.` : null}
      </p>
      {status.problem ? (
        <p role="alert" className="text-loss">
          {status.problem}
        </p>
      ) : null}
    </div>
  )
}

function PairWithCode({ kind, status }: { kind: ChatAppKind; status: ChatAppStatus }) {
  const [code, setCode] = useState<PairingCode | null>(null)
  const make = useMutation({ mutationFn: () => makePairingCode(kind), onSuccess: setCode })
  const expiresAt = code ? Date.parse(code.expires_at) / 1000 : null
  const left = useSecondsLeft(expiresAt)
  const live = code !== null && left !== null && left > 0
  const bot = code?.bot_username ?? status.bot_name ?? 'the bot'
  return (
    <div className="space-y-3">
      {live ? (
        <>
          <p className="font-mono text-2xl tracking-widest" data-testid="pairing-code">
            {code.code}
          </p>
          <p className="text-sm text-muted-foreground">
            Send <span className="font-mono text-foreground">pair {code.code}</span> to {bot} in a
            direct message in {APP_NAME[kind]}. It works once, and expires in {Math.ceil(left / 60)}{' '}
            min.
          </p>
          <CopyButton text={`pair ${code.code}`} label="Copy the message" />
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {code
            ? 'That code expired. Make a new one.'
            : `Make a one-time code, then send it to the bot in a direct message from your ${APP_NAME[kind]} account. Only that account reaches your bots.`}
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

function Paired({ kind, channel }: { kind: ChatAppKind; channel: ChatChannel }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {channel.label} talks to your bots in a direct message with the bot. Send bots there to pick
        a bot, new for a new chat, stop to stop an answer and usage for this week's usage
        {kind === 'slack' ? ', or use /openalgo' : ', or use the slash commands'}.
      </p>
      <AnswerSwitch kind={kind} enabled={channel.enabled} />
      <TradingSwitch kind={kind} trading={channel.trading} />
      <EndButton kind={kind} label="Unpair" />
    </div>
  )
}

function DiscordChannel({ current }: { current: string | null }) {
  const id = useId()
  const [typed, setTyped] = useState(current ?? '')
  const queryClient = useQueryClient()
  const pick = useMutation({
    mutationFn: (channelId: string | null) => pickDiscordChannel(channelId),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })
  const wanted = typed.trim()
  const valid = wanted === '' || DISCORD_CHANNEL_ID.test(wanted)
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>Also answer in one server channel</Label>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          id={id}
          className="max-w-64 font-mono"
          inputMode="numeric"
          placeholder="Channel ID"
          value={typed}
          aria-invalid={!valid}
          onChange={(event) => setTyped(event.target.value)}
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!valid || pick.isPending || wanted === (current ?? '')}
          onClick={() => pick.mutate(wanted === '' ? null : wanted)}
        >
          {wanted === '' ? 'Clear' : 'Save'}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Only you are answered there; anyone else's messages and button presses are ignored. Turn on
        Developer Mode in Discord, then right-click the channel and choose Copy Channel ID. It needs
        the Message Content intent.
      </p>
      <p className="text-xs font-medium text-foreground">
        Everyone who can open that channel can read the bot's answers there, your positions, orders
        and P&amp;L included. Pick a channel only you can open to keep them private.
      </p>
      {pick.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(pick.error, 'Could not change the channel')}
        </p>
      ) : null}
    </div>
  )
}

function DisconnectButton({ kind }: { kind: ChatAppKind }) {
  const queryClient = useQueryClient()
  const end = useMutation({
    mutationFn: () => disconnectChatApp(kind),
    onSettled: () => queryClient.invalidateQueries(CHANNELS),
  })
  return (
    <div className="space-y-1">
      <Button
        type="button"
        size="sm"
        variant="danger-outline"
        onClick={() => end.mutate()}
        disabled={end.isPending}
      >
        Disconnect {APP_NAME[kind]}
      </Button>
      <p className="text-xs text-muted-foreground">
        Closes the connection, removes the tokens from OpenAlgo and ends your pairing there.
      </p>
      {end.isError ? (
        <p role="alert" className="text-sm text-loss">
          {agentErrorMessage(end.error, `Could not disconnect ${APP_NAME[kind]}`)}
        </p>
      ) : null}
    </div>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId } from 'react'
import {
  agentErrorMessage,
  type ChatChannel,
  setChannelEnabled,
  setChannelTrading,
  unpairChannel,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { APP_NAME, CHANNELS } from './chatAppNames'

export type Kind = ChatChannel['kind']

export const TELEGRAM_TRADING_LABEL = 'Trade from Telegram'
export const WHATSAPP_TRADING_LABEL = 'Trade from WhatsApp'
export const SLACK_TRADING_LABEL = 'Trade from Slack'
export const DISCORD_TRADING_LABEL = 'Trade from Discord'

const TRADING_LABEL: Record<Kind, string> = {
  telegram: TELEGRAM_TRADING_LABEL,
  whatsapp: WHATSAPP_TRADING_LABEL,
  slack: SLACK_TRADING_LABEL,
  discord: DISCORD_TRADING_LABEL,
}

export const TELEGRAM_ANSWER_LABEL = 'Answer in Telegram'
export const WHATSAPP_ANSWER_LABEL = 'Answer in WhatsApp'
export const SLACK_ANSWER_LABEL = 'Answer in Slack'
export const DISCORD_ANSWER_LABEL = 'Answer in Discord'

const ANSWER_LABEL: Record<Kind, string> = {
  telegram: TELEGRAM_ANSWER_LABEL,
  whatsapp: WHATSAPP_ANSWER_LABEL,
  slack: SLACK_ANSWER_LABEL,
  discord: DISCORD_ANSWER_LABEL,
}

const HOW_TO_APPROVE: Record<Kind, string> = {
  telegram: 'press Approve, in Telegram or here',
  whatsapp: 'reply approve, in WhatsApp or here',
  slack: 'press Approve, in Slack or here',
  discord: 'press Approve, in Discord or here',
}

export function EndButton({ kind, label }: { kind: Kind; label: string }) {
  const queryClient = useQueryClient()
  const end = useMutation({
    mutationFn: () => unpairChannel(kind),
    onSuccess: () => queryClient.invalidateQueries(CHANNELS),
  })
  return (
    <>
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
export function AnswerSwitch({ kind, enabled }: { kind: Kind; enabled: boolean }) {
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

export function TradingSwitch({ kind, trading }: { kind: Kind; trading: boolean }) {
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

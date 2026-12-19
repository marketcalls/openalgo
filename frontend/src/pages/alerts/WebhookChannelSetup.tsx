import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, CircleAlert, Save, Send, ShieldCheck, Trash2 } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { Link } from 'react-router'

import {
  ALERT_CHANNELS_KEY,
  type AlertChannel,
  type AlertChannelList,
  alertsApi,
  alertsErrorMessage,
  type WebhookChannelName,
} from '@/api/alerts'
import { Alert, AlertDescription } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * The page reaches the frame's edges so its panels tile on hairlines (decision 9): the
 * margins undo the frame's padding, and the height keeps the column rule running to the
 * status strip.
 */
const PAGE =
  '-mx-3 -mt-3 flex min-h-[calc(100%+0.75rem)] flex-col md:-mb-3 md:min-h-[calc(100%+1.5rem)] xl:-m-4 xl:min-h-[calc(100%+2rem)]'

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** What differs between the providers: what a URL looks like and where to get one. */
const PROVIDERS: Record<WebhookChannelName, { placeholder: string; steps: string[] }> = {
  slack: {
    placeholder: 'https://hooks.slack.com/services/...',
    steps: [
      'In Slack, open api.slack.com/apps and create an app for your workspace ("From scratch").',
      'Open Incoming Webhooks, switch them on, and choose "Add New Webhook to Workspace".',
      'Pick the channel the alerts should go to, allow it, and copy the webhook URL.',
      'Paste the URL below and save it.',
    ],
  },
  discord: {
    placeholder: 'https://discord.com/api/webhooks/...',
    steps: [
      'In Discord, open the settings of the channel the alerts should go to (Edit Channel).',
      'Open Integrations, then Webhooks, and choose "New Webhook". You need the Manage Webhooks permission.',
      'Choose "Copy Webhook URL".',
      'Paste the URL below and save it.',
    ],
  },
}

/**
 * Set up Slack or Discord alerts: save, test or remove the channel's webhook.
 *
 * The webhook URL is a secret, so the field is masked, and once saved the URL
 * is never shown again: the server only reports that one is saved. Which
 * orders reach the channel is chosen on /alerts with the other channels.
 */
export default function WebhookChannelSetup({ channel: name }: { channel: WebhookChannelName }) {
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: ALERT_CHANNELS_KEY, queryFn: alertsApi.list })
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState<'save' | 'test' | 'remove' | null>(null)
  const [confirmRemove, setConfirmRemove] = useState(false)

  const channel = list.data?.channels.find((c) => c.name === name)
  const provider = PROVIDERS[name]

  const replace = (updated: AlertChannel) => {
    queryClient.setQueryData<AlertChannelList>(ALERT_CHANNELS_KEY, (current) =>
      current
        ? {
            ...current,
            channels: current.channels.map((c) => (c.name === updated.name ? updated : c)),
          }
        : current
    )
  }

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!channel) return
    setBusy('save')
    try {
      replace(await alertsApi.saveWebhook(name, url))
      setUrl('')
      showToast.success(`${channel.label} webhook saved. ${channel.label} alerts are on.`)
    } catch (error) {
      showToast.error(alertsErrorMessage(error, `The ${channel.label} webhook could not be saved.`))
    } finally {
      setBusy(null)
    }
  }

  const sendTest = async () => {
    if (!channel) return
    setBusy('test')
    try {
      showToast.success(await alertsApi.sendTest(name))
    } catch (error) {
      showToast.error(
        alertsErrorMessage(error, `The ${channel.label} test message could not be sent.`)
      )
    } finally {
      setBusy(null)
    }
  }

  const remove = async () => {
    if (!channel) return
    setConfirmRemove(false)
    setBusy('remove')
    try {
      replace(await alertsApi.forgetWebhook(name))
      showToast.success(`${channel.label} webhook removed. ${channel.label} alerts are off.`)
    } catch (error) {
      showToast.error(
        alertsErrorMessage(error, `The ${channel.label} webhook could not be removed.`)
      )
    } finally {
      setBusy(null)
    }
  }

  if (list.isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-24 text-sm leading-5 text-text-2">
        <Spinner />
        Loading
      </div>
    )
  }

  if (list.isError || !channel) {
    return (
      <div>
        <Alert variant="destructive">
          <CircleAlert />
          <AlertDescription>
            {alertsErrorMessage(list.error, 'The alert settings could not be loaded.')}
          </AlertDescription>
        </Alert>
      </div>
    )
  }

  const saved = channel.status.configured

  return (
    <div className={PAGE}>
      <div
        className={cn(
          'border-b border-line bg-surface p-3 text-sm leading-5 text-text-2 xl:p-4',
          RULE
        )}
      >
        <Link
          to="/alerts"
          className="-ml-1 inline-flex h-7 items-center gap-1.5 rounded-md px-1 text-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:h-11"
        >
          <ArrowLeft className="size-4" />
          All alert channels
        </Link>
        <h1 className="sr-only">{channel.label} alerts</h1>
        <p className="mt-1">
          OpenAlgo posts your order alerts to a {channel.label} channel through an incoming webhook.
          Choose which orders it hears about on the{' '}
          <Link
            to="/alerts"
            className="text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current"
          >
            Alerts page
          </Link>
          .
        </p>
      </div>

      <div className="grid flex-1 content-start lg:grid-cols-[360px_minmax(0,1fr)] lg:content-stretch xl:grid-cols-[400px_minmax(0,1fr)]">
        <Card className={cn('border-0 border-b lg:border-r lg:border-b-0', RULE)}>
          <CardHeader>
            <CardTitle>Status</CardTitle>
            <CardAction>
              {channel.enabled ? (
                <Badge variant="profit">On</Badge>
              ) : (
                <Badge variant="secondary">Off</Badge>
              )}
            </CardAction>
          </CardHeader>
          <CardContent className="space-y-3">
            <p className="text-sm leading-5 text-text-2">{channel.status.detail}</p>
            {saved && (
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="secondary"
                  className={TOUCH}
                  disabled={!channel.enabled || busy !== null}
                  onClick={sendTest}
                >
                  {busy === 'test' ? <Spinner /> : <Send />}
                  Send test
                </Button>
                <Button
                  variant="danger-outline"
                  className={TOUCH}
                  disabled={busy !== null}
                  onClick={() => setConfirmRemove(true)}
                >
                  <Trash2 />
                  Remove webhook
                </Button>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="min-w-0 border-0">
          <CardHeader>
            <CardTitle>{saved ? 'Replace the webhook' : 'Add a webhook'}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="space-y-2 text-sm leading-5">
              <p className="text-text-2">How to get one:</p>
              <ol className="list-decimal space-y-2 pl-6 text-foreground marker:font-mono marker:text-xs marker:text-text-3">
                {provider.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </div>
            <form onSubmit={save} className="space-y-3">
              <div className="space-y-2">
                <Label htmlFor="webhook-url">Webhook URL</Label>
                <Input
                  id="webhook-url"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={provider.placeholder}
                  className="h-9 max-md:h-11"
                  value={url}
                  onChange={(event) => setUrl(event.target.value)}
                />
              </div>
              <Button
                type="submit"
                size="lg"
                className="max-md:h-11 max-md:w-full"
                disabled={!url.trim() || busy !== null}
              >
                {busy === 'save' ? <Spinner /> : <Save />}
                Save webhook
              </Button>
            </form>
            <p className="flex items-start gap-2 text-xs leading-4 text-text-2">
              <ShieldCheck className="size-4 shrink-0 text-text-3" />
              Anyone holding this URL can post to your channel. OpenAlgo stores it encrypted, never
              shows it again, and only sends it to {channel.label}.
            </p>
          </CardContent>
        </Card>
      </div>

      <AlertDialog open={confirmRemove} onOpenChange={setConfirmRemove}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Remove the {channel.label} webhook?</AlertDialogTitle>
            <AlertDialogDescription>
              {channel.label} alerts stop until you save a webhook again. The webhook itself is not
              deleted in {channel.label}.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
              onClick={remove}
            >
              Remove
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

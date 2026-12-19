import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CircleAlert, Send } from 'lucide-react'
import { type CSSProperties, useState } from 'react'
import { Link } from 'react-router'

import {
  ALERT_CHANNELS_KEY,
  type AlertChannel,
  type AlertChannelList,
  type AlertChannelName,
  alertsApi,
  alertsErrorMessage,
} from '@/api/alerts'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Spinner } from '@/components/ui/page-loader'
import { Switch } from '@/components/ui/switch'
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

/** The band under the top bar that holds the page's description. */
const BAND = cn(
  'min-h-14 border-b border-line bg-surface p-3 text-sm leading-5 text-text-2 xl:p-4',
  RULE
)

/** Column labels over a grid. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** On a phone a routing row puts the group over one checkbox per channel. */
const PHONE_ROW = 'max-md:grid max-md:grid-cols-[repeat(var(--channels),minmax(0,1fr))]'

/** The page's own description, under its title in the top bar. */
function Band() {
  return (
    <div className={BAND}>
      <h1 className="sr-only">Alerts</h1>
      <p>
        Choose where OpenAlgo tells you about your orders and your bots, and which events each
        channel hears about. An order that fails on its own is never sent as an alert; a basket,
        split or options alert lists any of its orders that were rejected.
      </p>
    </div>
  )
}

/**
 * Every alert channel on one page.
 *
 * A card per channel says how it stands, switches it on or off, sends a test
 * and links to the channel's own setup page (/telegram, /whatsapp, /slack,
 * /discord). Below them, one row per group of events and one column per
 * channel chooses which events each channel hears about.
 *
 * The server decides everything this page shows: what is configured, what is
 * ready and why not. The page only renders it and sends the trader's changes.
 *
 * **One save per action at a time.** Every action in flight is tracked by its
 * own key, so one finishing never re-enables another. A channel's routing
 * row is one key: each save sends the whole list of groups, so a second tick
 * made while the first was saving would be built from the list as it was
 * before the first, and undo it.
 */
export default function AlertsIndex() {
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: ALERT_CHANNELS_KEY, queryFn: alertsApi.list })
  const [pending, setPending] = useState<ReadonlySet<string>>(new Set())

  /** Run one action under ``key``, which stays pending until it ends. */
  const track = async (key: string, action: () => Promise<void>) => {
    setPending((current) => new Set(current).add(key))
    try {
      await action()
    } finally {
      setPending((current) => {
        const next = new Set(current)
        next.delete(key)
        return next
      })
    }
  }

  /** Put one channel's new state into the cached list. */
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

  const change = (
    channel: AlertChannel,
    update: { enabled?: boolean; categories?: string[] },
    key: string
  ) =>
    track(key, async () => {
      try {
        replace(await alertsApi.update(channel.name, update))
      } catch (error) {
        showToast.error(alertsErrorMessage(error, `Could not save the ${channel.label} settings.`))
      }
    })

  const sendTest = (name: AlertChannelName, label: string) =>
    track(`test:${name}`, async () => {
      try {
        showToast.success(await alertsApi.sendTest(name))
      } catch (error) {
        showToast.error(alertsErrorMessage(error, `The ${label} test message could not be sent.`))
      }
    })

  if (list.isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-24 text-sm leading-5 text-text-2">
        <Spinner />
        Loading alert channels
      </div>
    )
  }

  if (list.isError || !list.data) {
    return (
      <div className={PAGE}>
        <Band />
        <div className="p-3 xl:p-4">
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>
              {alertsErrorMessage(list.error, 'The alert channels could not be loaded.')}
            </AlertDescription>
          </Alert>
        </div>
      </div>
    )
  }

  const { categories, channels } = list.data

  return (
    <div className={PAGE}>
      <Band />

      <div className="grid flex-1 content-start xl:grid-cols-[400px_minmax(0,1fr)] xl:content-stretch">
        <div
          className={cn(
            'grid content-start md:grid-cols-2 xl:grid-cols-1 xl:border-r xl:border-line',
            RULE
          )}
        >
          {channels.map((channel) => (
            <ChannelCard
              key={channel.name}
              channel={channel}
              pending={pending}
              onToggle={(enabled) => change(channel, { enabled }, `toggle:${channel.name}`)}
              onTest={() => sendTest(channel.name, channel.label)}
            />
          ))}
        </div>

        <Card className="min-w-0 border-0">
          <CardHeader>
            <CardTitle>Which events each channel hears about</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <p className="border-b border-grid p-(--card-pad) text-sm leading-5 text-text-2">
              A channel that is switched off receives nothing, whatever is ticked here. Its groups
              can still be chosen, ready for when it is switched on.
            </p>
            <div className="overflow-x-auto">
              <table
                className="w-full text-sm max-md:block"
                // A fixed column per channel, so a fifth or sixth channel fits without re-layout.
                style={{ '--channels': channels.length } as CSSProperties}
              >
                <thead className="bg-raised max-md:block">
                  <tr className={cn('border-b border-line', RULE, PHONE_ROW)}>
                    <th
                      className={cn(
                        MICRO,
                        'h-8 px-3 text-left align-middle max-md:sr-only xl:px-4'
                      )}
                    >
                      Events
                    </th>
                    {channels.map((channel) => (
                      <th
                        key={channel.name}
                        className={cn(
                          MICRO,
                          'h-8 w-24 px-2 py-2 text-center align-middle lg:w-28 xl:w-26 max-md:w-auto',
                          pending.has(`route:${channel.name}`) && 'opacity-50'
                        )}
                      >
                        {channel.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="max-md:block">
                  {categories.map((category) => (
                    <tr
                      key={category.id}
                      className={cn('border-b border-grid last:border-0', PHONE_ROW, 'max-md:pt-2')}
                    >
                      <td className="px-3 py-2 align-middle max-md:col-span-full md:h-14 xl:px-4">
                        <div className="leading-5 font-medium text-foreground">
                          {category.label}
                        </div>
                        <div className="text-xs leading-4 text-text-2">{category.description}</div>
                      </td>
                      {channels.map((channel) => {
                        const ticked = channel.categories.includes(category.id)
                        // One key per channel: its saves are serialised.
                        const key = `route:${channel.name}`
                        return (
                          <td
                            key={channel.name}
                            className="px-2 text-center align-middle max-md:flex max-md:h-11 max-md:items-center max-md:justify-center"
                          >
                            <Checkbox
                              aria-label={`${category.label} on ${channel.label}`}
                              // The box is 16; a phone gets a 44 target around it.
                              className="relative align-middle max-md:after:absolute max-md:after:-inset-3.5"
                              checked={ticked}
                              disabled={pending.has(key)}
                              onCheckedChange={(next) =>
                                change(
                                  channel,
                                  {
                                    categories: next
                                      ? [...channel.categories, category.id]
                                      : channel.categories.filter((id) => id !== category.id),
                                  },
                                  key
                                )
                              }
                            />
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

interface ChannelCardProps {
  channel: AlertChannel
  pending: ReadonlySet<string>
  onToggle: (enabled: boolean) => void
  onTest: () => void
}

function ChannelCard({ channel, pending, onToggle, onTest }: ChannelCardProps) {
  const { status } = channel
  // A webhook channel has nothing to switch on until its webhook is saved.
  const canSwitchOn = !channel.uses_webhook || status.configured
  const setupLabel = channel.uses_webhook
    ? `Set up ${channel.label}`
    : `Open ${channel.label} settings`

  return (
    <div className={cn('border-b border-line p-3 md:odd:border-r xl:p-4 xl:odd:border-r-0', RULE)}>
      <div className="flex min-h-7 items-center gap-2 max-md:min-h-11">
        <div className="text-base leading-6 font-semibold text-foreground">{channel.label}</div>
        <StatusBadge channel={channel} />
        <Switch
          aria-label={`Send alerts to ${channel.label}`}
          // The track is 28 by 16; a phone gets a 44 target around it.
          className="relative ml-auto max-md:after:absolute max-md:after:-inset-x-2 max-md:after:-inset-y-3.5"
          checked={channel.enabled}
          disabled={pending.has(`toggle:${channel.name}`) || (!channel.enabled && !canSwitchOn)}
          onCheckedChange={onToggle}
        />
      </div>
      <p className="mt-2 text-sm leading-5 text-text-2">{status.detail}</p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button
          size="sm"
          variant="secondary"
          className={TOUCH}
          disabled={!channel.enabled || !status.ready || pending.has(`test:${channel.name}`)}
          onClick={onTest}
        >
          {pending.has(`test:${channel.name}`) ? <Spinner /> : <Send />}
          Send test
        </Button>
        <Button size="sm" variant="link" className={TOUCH} asChild>
          <Link to={channel.setup_path}>
            {setupLabel}
            <ArrowRight />
          </Link>
        </Button>
      </div>
    </div>
  )
}

/** Ready in profit, waiting on the trader in warning, off in neutral. */
function StatusBadge({ channel }: { channel: AlertChannel }) {
  if (!channel.enabled) return <Badge variant="secondary">Off</Badge>
  if (channel.status.ready) return <Badge variant="profit">Ready</Badge>
  return <Badge variant="warning">{channel.status.configured ? 'Not ready' : 'Needs setup'}</Badge>
}

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Info, LogOut, MonitorSmartphone, Smartphone, TriangleAlert, Tv } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type Catalogue,
  type DeviceRow,
  DevicesApiError,
  devicesApi,
  type EndedDeviceRow,
  networkPhrase,
  type SignInUnavailable,
  signInOffReason,
  signInUnavailableReason,
  TRADING_SCOPE,
} from '@/api/devices'
import { SignInUnavailableText, TradingOffText } from '@/components/devices/SignInOff'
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
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { endedReason, formatDay, quotedName, timeAgo, viaPhrase } from '@/lib/deviceText'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/**
 * Connected devices: every phone and TV signed in to this OpenAlgo with a
 * code, when, where and from where it was approved and last used, and Sign
 * out, which takes effect at once (REST refuses its next request and its
 * live feed closes). No pending sign-in requests are ever listed: a request
 * is reachable only by its code.
 *
 * Opens before a broker login: a device is linked to the OpenAlgo account,
 * not to today's broker session. Permission labels come from the server's
 * catalogue.
 *
 * While device sign-in is turned off (Admin, Device sign-in) the devices are
 * still listed and can be signed out: turning it off signs nobody out, so
 * they work again when it is turned back on.
 *
 * Design: docs/prd/device-auth.md, "Connected devices page".
 */

function errorStatus(error: unknown): number {
  return error instanceof DevicesApiError ? error.status : 0
}

function labelsFor(
  row: DeviceRow,
  catalogue: Catalogue | undefined
): { scope: string; label: string }[] {
  const byName = new Map((catalogue?.scopes ?? []).map((s) => [s.name, s.label]))
  return row.scopes.map((name, i) => ({
    scope: name,
    label: byName.get(name) ?? row.scope_labels[i] ?? name,
  }))
}

/**
 * The permissions as one tag per label. Several tags would be read as one run
 * of words, so a screen reader gets the comma list instead; a single tag is
 * read as it is.
 */
function Permissions({ labels }: { labels: { scope: string; label: string }[] }) {
  const several = labels.length > 1
  return (
    // A paragraph for its role, so it holds only phrasing content: Badge is a span.
    <p className="text-xs leading-4">
      <span className="sr-only">May use: </span>
      {several && <span className="sr-only">{labels.map((l) => l.label).join(', ')}</span>}
      <span aria-hidden={several || undefined} className="flex flex-wrap gap-1">
        {labels.map((l) => (
          <Badge key={l.scope} variant="secondary">
            {l.label}
          </Badge>
        ))}
      </span>
    </p>
  )
}

// One panel of the tiling: a hairline under it and none around it.
const PANEL = 'border-0 border-b'
// A rule drawn by the page itself, dashed in Analyzer like the panels'.
const RULE = 'border-line [--tw-border-style:var(--rule-style)]'
// The lines between rows, dashed in Analyzer. The rule style does not inherit,
// so it is set on each row, the element that draws the line.
const ROWS = 'divide-grid divide-y [&>*]:[--tw-border-style:var(--rule-style)]'
// 32 on desktop and tablet, 44 on a phone.
const TOUCH = 'h-11 md:h-8'

/** An address in mono with its network in words, or the words for none. */
function Where({ ip, network }: { ip: string | null; network: string | null }) {
  if (!ip) return <>an address that was not recorded</>
  return (
    <>
      <span className="text-foreground font-mono">{ip}</span> ({networkPhrase(network)})
    </>
  )
}

function ClientIcon({ clientId }: { clientId: string }) {
  const Icon = clientId === 'openalgo-tv' ? Tv : Smartphone
  return <Icon className="text-text-2 size-5 shrink-0" aria-hidden="true" />
}

function ActiveDevice({
  row,
  catalogue,
  onSignOut,
}: {
  row: DeviceRow
  catalogue: Catalogue | undefined
  onSignOut: (row: DeviceRow) => void
}) {
  const trading = row.scopes.includes(TRADING_SCOPE) && row.trading_ends_at
  return (
    // Below 1024 the sentences run under the identity; from 1024 they sit
    // beside it, with Sign out always at the right.
    <li
      data-device-row="active"
      className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-2 px-(--card-pad) py-(--card-pad) lg:grid-cols-[300px_minmax(0,1fr)_auto] lg:gap-x-6 xl:grid-cols-[360px_minmax(0,1fr)_auto]"
    >
      <div className="col-start-1 row-start-1 flex min-w-0 gap-3">
        <ClientIcon clientId={row.client_id} />
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-foreground text-sm leading-5 font-semibold break-all">
              {quotedName(row.device_name)}
            </h3>
            {row.new && <Badge variant="info">New</Badge>}
          </div>
          <p className="text-text-2 text-xs leading-4">{row.client_name}</p>
          <Permissions labels={labelsFor(row, catalogue)} />
        </div>
      </div>
      <Button
        variant="outline"
        size="sm"
        className="col-start-2 row-start-1 h-11 self-start px-[15px] md:h-7 md:px-[9px] lg:col-start-3"
        onClick={() => onSignOut(row)}
      >
        <LogOut aria-hidden="true" />
        Sign out
      </Button>
      <div className="text-text-2 col-span-2 row-start-2 space-y-1 pl-8 text-xs leading-4 lg:col-span-1 lg:col-start-2 lg:row-start-1 lg:pl-0">
        <p>
          Approved on {formatDay(row.approved_at)} from{' '}
          <Where ip={row.approved_ip} network={row.approved_network} />. Requested from{' '}
          <Where ip={row.requested_ip} network={row.requested_network} />.
        </p>
        <p>
          {row.last_used_at ? (
            <>
              Last used {timeAgo(row.last_used_at)} from{' '}
              <Where ip={row.last_used_ip} network={row.last_used_network} />, by{' '}
              {viaPhrase(row.last_used_via)}.
            </>
          ) : (
            'Not used yet.'
          )}
        </p>
        {row.lapses_at && <p>{`Signs out on ${formatDay(row.lapses_at)} if unused.`}</p>}
        {trading && (
          <p>{`Trading ends on ${formatDay(row.trading_ends_at)}; approve it again after that.`}</p>
        )}
      </div>
    </li>
  )
}

function EndedDevice({ row }: { row: EndedDeviceRow }) {
  // An ended session's row is dimmed to 60%; the text inside steps up a tone
  // so it still reads through the dimming.
  return (
    <li
      data-device-row="recent"
      className="grid gap-x-6 gap-y-1 px-(--card-pad) py-3 opacity-60 lg:grid-cols-[300px_minmax(0,1fr)] lg:items-center xl:grid-cols-[360px_minmax(0,1fr)]"
    >
      <div className="flex min-w-0 gap-3">
        <ClientIcon clientId={row.client_id} />
        <div className="min-w-0">
          <h3 className="text-foreground text-sm leading-5 font-medium break-all">
            {quotedName(row.device_name)}
          </h3>
          <p className="text-text-2 text-xs leading-4">{row.client_name}</p>
        </div>
      </div>
      <p className="text-text-2 pl-8 text-xs leading-4 lg:pl-0 lg:text-sm lg:leading-5">
        <span data-testid="ended-reason">{endedReason(row.reason)}</span>
        {row.ended_at ? <span>{` on ${formatDay(row.ended_at)}`}</span> : null}
      </p>
    </li>
  )
}

/** The notices strip under the band; it collapses when none applies. */
function Notices({
  offReason,
  catalogue,
  catalogueError,
  listError,
}: {
  offReason: SignInUnavailable | null
  catalogue: Catalogue | undefined
  catalogueError: Error | null
  listError: Error | null
}) {
  return (
    <div className={cn('space-y-2 border-b p-3 empty:hidden xl:p-4', RULE)}>
      {offReason && (
        <Alert variant="info">
          <Info aria-hidden="true" />
          <AlertDescription>
            <span>
              <SignInUnavailableText reason={offReason} />
            </span>
          </AlertDescription>
        </Alert>
      )}
      {!offReason && catalogue && !catalogue.write_enabled && (
        <Alert variant="info">
          <Info aria-hidden="true" />
          <AlertDescription>
            <span>
              <TradingOffText />
            </span>
          </AlertDescription>
        </Alert>
      )}
      {catalogue && !catalogue.has_api_key && (
        <Alert variant="warning">
          <TriangleAlert aria-hidden="true" />
          <AlertDescription>
            Create your API key on the{' '}
            <Link to="/apikey" className="font-medium underline underline-offset-4">
              API Key page
            </Link>{' '}
            first. Your devices use it on the server and never see it.
          </AlertDescription>
        </Alert>
      )}
      {catalogueError && (
        <Alert variant="destructive">
          <AlertDescription>{catalogueError.message}</AlertDescription>
        </Alert>
      )}
      {listError && (
        <Alert variant="destructive">
          <AlertDescription>{listError.message}</AlertDescription>
        </Alert>
      )}
    </div>
  )
}

/** Three placeholder rows in the shape of a signed-in device. */
function DeviceRowsLoading() {
  return (
    <div className={ROWS}>
      {[0, 1, 2].map((slot) => (
        <div
          key={slot}
          className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 px-(--card-pad) py-(--card-pad) lg:grid-cols-[300px_minmax(0,1fr)_auto] lg:gap-6 xl:grid-cols-[360px_minmax(0,1fr)_auto]"
        >
          <div className="space-y-2">
            <Skeleton className="h-4 w-2/5" />
            <Skeleton className="h-3 w-1/4" />
            <Skeleton className="h-4 w-1/2" />
          </div>
          <div className="col-span-2 row-start-2 space-y-2 lg:col-span-1 lg:col-start-2 lg:row-start-1">
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-3/4" />
            <Skeleton className="h-3 w-2/5" />
          </div>
          <Skeleton className="col-start-2 row-start-1 h-11 w-24 md:h-7 md:w-20 lg:col-start-3" />
        </div>
      ))}
    </div>
  )
}

export default function ConnectedDevices() {
  const queryClient = useQueryClient()
  // Discovery says whether device sign-in is on; the session API answers
  // either way, so the devices are listed and can be signed out while it is
  // off. A server without the session API (a 404) says why through discovery.
  const off = useQuery({
    queryKey: ['devices', 'off'],
    queryFn: () => signInOffReason(),
    retry: false,
  })
  const catalogue = useQuery({
    queryKey: ['devices', 'catalogue'],
    queryFn: () => devicesApi.catalogue(),
    enabled: off.isSuccess,
    retry: false,
  })
  const missing = catalogue.isError && errorStatus(catalogue.error) === 404
  const unavailable = useQuery({
    queryKey: ['devices', 'unavailable'],
    queryFn: async () => (await signInUnavailableReason()) ?? 'unknown',
    enabled: missing,
    retry: false,
  })
  const list = useQuery({
    queryKey: ['devices', 'list'],
    queryFn: () => devicesApi.list(),
    enabled: catalogue.isSuccess,
    retry: false,
  })

  const [confirming, setConfirming] = useState<DeviceRow | null>(null)
  const [confirmAll, setConfirmAll] = useState(false)
  const [replaceKey, setReplaceKey] = useState(false)
  const [busy, setBusy] = useState(false)

  const active = list.data?.active ?? []
  const recent = list.data?.recent ?? []
  const offReason: SignInUnavailable | null = useMemo(() => {
    if (off.data) return off.data
    if (catalogue.data && !catalogue.data.device_auth_enabled) return 'turned_off'
    if (missing) return (unavailable.data as SignInUnavailable | undefined) ?? null
    return null
  }, [off.data, catalogue.data, missing, unavailable.data])

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['devices', 'list'] })

  const signOut = async (row: DeviceRow) => {
    setBusy(true)
    try {
      await devicesApi.signOut(row.device_id)
      queryClient.setQueryData(['devices', 'list'], {
        active: active.filter((d) => d.device_id !== row.device_id),
        recent,
      })
      showToast.success(`${quotedName(row.device_name)} is signed out.`, 'system')
    } catch (error) {
      showToast.error(
        error instanceof Error ? error.message : 'That did not work. Try again.',
        'system'
      )
    } finally {
      setBusy(false)
      refresh()
    }
  }

  const signOutAll = async () => {
    setBusy(true)
    try {
      const outcome = await devicesApi.signOutAll(replaceKey)
      queryClient.setQueryData(['devices', 'list'], { active: [], recent })
      const devices = `${outcome.signed_out} ${outcome.signed_out === 1 ? 'device' : 'devices'}`
      showToast.success(
        outcome.signing_key_replaced
          ? `Signed out ${devices} and replaced the signing key.`
          : `Signed out ${devices}.`,
        'system'
      )
    } catch (error) {
      showToast.error(
        error instanceof Error ? error.message : 'That did not work. Try again.',
        'system'
      )
    } finally {
      setBusy(false)
      setReplaceKey(false)
      refresh()
    }
  }

  return (
    <div data-page-flush>
      {/* The top bar carries the title; the h1 stays for assistive technology. */}
      <div
        className={cn(
          'bg-surface flex flex-col gap-3 border-b px-3 py-3 md:min-h-14 md:flex-row md:items-center md:justify-between md:gap-4 xl:px-4',
          RULE
        )}
      >
        <div className="min-w-0">
          <h1 className="sr-only">Connected devices</h1>
          <p className="text-text-2 text-sm leading-5">
            Phones and TVs signed in to this OpenAlgo with a code. Signing one out takes effect at
            once.
          </p>
        </div>
        {catalogue.isSuccess && (
          <Button
            variant="danger-outline"
            className={cn(TOUCH, 'w-full shrink-0 md:w-auto')}
            onClick={() => setConfirmAll(true)}
            disabled={busy || active.length === 0}
          >
            Sign out all devices
          </Button>
        )}
      </div>

      <Notices
        offReason={offReason}
        catalogue={catalogue.data}
        catalogueError={catalogue.isError && !missing ? (catalogue.error as Error) : null}
        listError={list.isError ? (list.error as Error) : null}
      />

      {catalogue.isSuccess && (
        <Card className={PANEL}>
          <CardHeader>
            <CardTitle>
              <h2>Signed in</h2>
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <p className={cn('text-text-2 border-b px-(--card-pad) py-3 text-xs leading-4', RULE)}>
              To sign a device in, start the sign-in in the OpenAlgo app on it and approve the code
              here in the browser.
            </p>
            {list.isLoading ? (
              <DeviceRowsLoading />
            ) : list.isSuccess && active.length === 0 ? (
              <div className="flex flex-col items-center gap-2 px-6 py-8 text-center">
                <MonitorSmartphone className="text-text-3 size-6" aria-hidden="true" />
                <p className="text-foreground text-sm leading-5 font-medium">
                  No devices are signed in.
                </p>
              </div>
            ) : (
              <ul className={ROWS}>
                {active.map((row) => (
                  <ActiveDevice
                    key={row.device_id}
                    row={row}
                    catalogue={catalogue.data}
                    onSignOut={setConfirming}
                  />
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      )}

      {recent.length > 0 && (
        <Card className={PANEL}>
          <section>
            <CardHeader>
              <CardTitle>
                <h2>Signed out in the last 30 days</h2>
              </CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <ul className={ROWS}>
                {recent.map((row) => (
                  <EndedDevice key={`${row.device_id}-${row.ended_at}`} row={row} />
                ))}
              </ul>
            </CardContent>
          </section>
        </Card>
      )}

      <AlertDialog open={confirming !== null} onOpenChange={(open) => !open && setConfirming(null)}>
        <AlertDialogContent role="alertdialog">
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirming ? `Sign out ${quotedName(confirming.device_name)}?` : 'Sign out?'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              It stops working at once, including its live feed. It can sign in again with a new
              code.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={TOUCH}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), TOUCH)}
              onClick={() => {
                const row = confirming
                setConfirming(null)
                if (row) signOut(row)
              }}
            >
              Sign out
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={confirmAll}
        onOpenChange={(open) => {
          setConfirmAll(open)
          if (!open) setReplaceKey(false)
        }}
      >
        <AlertDialogContent role="alertdialog">
          <AlertDialogHeader>
            <AlertDialogTitle>Sign out all devices?</AlertDialogTitle>
            <AlertDialogDescription>
              Every device stops working at once, including its live feed. Each can sign in again
              with a new code.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="bg-raised flex items-start gap-3 rounded-md p-3">
            <Checkbox
              id="replace-signing-key"
              checked={replaceKey}
              onCheckedChange={(value) => setReplaceKey(value === true)}
              aria-describedby="replace-signing-key-help"
              className="mt-0.5"
            />
            <div className="space-y-1">
              <Label htmlFor="replace-signing-key">Also replace the signing key</Label>
              <p id="replace-signing-key-help" className="text-text-2 text-xs leading-4">
                Use this if you think a device's sign-in was stolen. Every access token stops at
                once, including Remote MCP clients', which sign in again by themselves.
              </p>
            </div>
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel className={TOUCH}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), TOUCH)}
              onClick={() => {
                setConfirmAll(false)
                signOutAll()
              }}
            >
              Sign out all
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

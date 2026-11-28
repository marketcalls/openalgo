import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LogOut, MonitorSmartphone, Smartphone, Tv } from 'lucide-react'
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
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { endedReason, formatDay, quotedName, timeAgo, viaPhrase } from '@/lib/deviceText'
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
 * Design: docs/prd/device-auth.md, "Connected devices page".
 */

const UNAVAILABLE: Record<SignInUnavailable, string> = {
  turned_off:
    'Device sign-in is turned off on this server. To use it, set DEVICE_AUTH_ENABLED to True in .env and restart OpenAlgo.',
  server_not_ready:
    'Device sign-in cannot start on this server because API_KEY_PEPPER in .env is shorter than 32 characters.',
  unknown: 'Device sign-in is not available on this server.',
}
const WRITES_OFF =
  'Trading is turned off for devices on this server (DEVICE_AUTH_WRITE_ENABLED is False). Devices can read market data and your account, but cannot place orders.'

function errorStatus(error: unknown): number {
  return error instanceof DevicesApiError ? error.status : 0
}

function labelsFor(row: DeviceRow, catalogue: Catalogue | undefined): string {
  const byName = new Map((catalogue?.scopes ?? []).map((s) => [s.name, s.label]))
  const labels = row.scopes.map((name, i) => byName.get(name) ?? row.scope_labels[i] ?? name)
  return labels.join(', ')
}

function where(ip: string | null, network: string | null): string {
  return ip ? `${ip} (${networkPhrase(network)})` : 'an address that was not recorded'
}

function ClientIcon({ clientId }: { clientId: string }) {
  const Icon = clientId === 'openalgo-tv' ? Tv : Smartphone
  return <Icon className="h-5 w-5 shrink-0 text-muted-foreground" aria-hidden="true" />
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
    <li data-device-row="active" className="rounded-lg border p-4 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <ClientIcon clientId={row.client_id} />
          <h3 className="font-semibold break-all">{quotedName(row.device_name)}</h3>
          {row.new && <Badge variant="secondary">New</Badge>}
        </div>
        <Button variant="outline" size="sm" onClick={() => onSignOut(row)}>
          <LogOut className="h-4 w-4 mr-2" aria-hidden="true" />
          Sign out
        </Button>
      </div>
      <p className="text-sm text-muted-foreground">{row.client_name}</p>
      <p className="text-sm">
        <span className="sr-only">May use: </span>
        <span>{labelsFor(row, catalogue)}</span>
      </p>
      <div className="text-sm text-muted-foreground space-y-1">
        <p>
          {`Approved on ${formatDay(row.approved_at)} from ${where(row.approved_ip, row.approved_network)}. Requested from ${where(row.requested_ip, row.requested_network)}.`}
        </p>
        <p>
          {row.last_used_at
            ? `Last used ${timeAgo(row.last_used_at)} from ${where(row.last_used_ip, row.last_used_network)}, by ${viaPhrase(row.last_used_via)}.`
            : 'Not used yet.'}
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
  return (
    <li data-device-row="recent" className="rounded-lg border p-4 space-y-1 opacity-60">
      <div className="flex items-center gap-2">
        <ClientIcon clientId={row.client_id} />
        <h3 className="font-medium break-all">{quotedName(row.device_name)}</h3>
      </div>
      <p className="text-sm text-muted-foreground">{row.client_name}</p>
      <p className="text-sm">
        <span data-testid="ended-reason">{endedReason(row.reason)}</span>
        {row.ended_at ? <span>{` on ${formatDay(row.ended_at)}`}</span> : null}
      </p>
    </li>
  )
}

export default function ConnectedDevices() {
  const queryClient = useQueryClient()
  // Discovery first: while device sign-in is off the session API is not
  // there, and a 404 from it before a broker login counts against the
  // trader's own address.
  const off = useQuery({
    queryKey: ['devices', 'off'],
    queryFn: () => signInOffReason(),
    retry: false,
  })
  const catalogue = useQuery({
    queryKey: ['devices', 'catalogue'],
    queryFn: () => devicesApi.catalogue(),
    enabled: off.isSuccess && off.data === null,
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
    <div className="py-6 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <MonitorSmartphone className="h-6 w-6" aria-hidden="true" />
            Connected devices
          </h1>
          <p className="text-muted-foreground mt-1">
            Phones and TVs signed in to this OpenAlgo with a code. Signing one out takes effect at
            once.
          </p>
        </div>
        {catalogue.isSuccess && (
          <Button
            variant="destructive"
            onClick={() => setConfirmAll(true)}
            disabled={busy || active.length === 0}
          >
            Sign out all devices
          </Button>
        )}
      </div>

      {offReason && (
        <Alert>
          <AlertDescription>{UNAVAILABLE[offReason]}</AlertDescription>
        </Alert>
      )}
      {catalogue.data && !catalogue.data.write_enabled && (
        <Alert>
          <AlertDescription>{WRITES_OFF}</AlertDescription>
        </Alert>
      )}
      {catalogue.data && !catalogue.data.has_api_key && (
        <Alert variant="warning">
          <AlertDescription>
            Create your API key on the{' '}
            <Link to="/apikey" className="font-medium underline">
              API Key page
            </Link>{' '}
            first. Your devices use it on the server and never see it.
          </AlertDescription>
        </Alert>
      )}
      {catalogue.isError && !missing && (
        <Alert variant="destructive">
          <AlertDescription>{(catalogue.error as Error).message}</AlertDescription>
        </Alert>
      )}
      {list.isError && (
        <Alert variant="destructive">
          <AlertDescription>{(list.error as Error).message}</AlertDescription>
        </Alert>
      )}

      {catalogue.isSuccess && (
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>Signed in</h2>
            </CardTitle>
            <CardDescription>
              To sign a device in, start the sign-in in the OpenAlgo app on it and approve the code
              here in the browser.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {list.isSuccess && active.length === 0 ? (
              <p className="text-sm text-muted-foreground">No devices are signed in.</p>
            ) : (
              <ul className="space-y-3">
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
        <section className="space-y-3">
          <h2 className="text-lg font-semibold">Signed out in the last 30 days</h2>
          <ul className="space-y-3">
            {recent.map((row) => (
              <EndedDevice key={`${row.device_id}-${row.ended_at}`} row={row} />
            ))}
          </ul>
        </section>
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
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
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
          <div className="flex items-start gap-3 rounded-lg border p-3">
            <Checkbox
              id="replace-signing-key"
              checked={replaceKey}
              onCheckedChange={(value) => setReplaceKey(value === true)}
              aria-describedby="replace-signing-key-help"
              className="mt-0.5"
            />
            <div className="space-y-1">
              <Label htmlFor="replace-signing-key">Also replace the signing key</Label>
              <p id="replace-signing-key-help" className="text-sm text-muted-foreground">
                Use this if you think a device's sign-in was stolen. Every access token stops at
                once, including Remote MCP clients', which sign in again by themselves.
              </p>
            </div>
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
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

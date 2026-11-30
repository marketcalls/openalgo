import {
  AlertTriangle,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Loader2,
  MonitorSmartphone,
  Power,
  RefreshCw,
  Save,
} from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { adminApi } from '@/api/admin'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import type { DeviceSignInResponse, DeviceSignInSettings } from '@/types/admin'
import { showToast } from '@/utils/toast'

/**
 * Admin, Device sign-in: whether the OpenAlgo mobile and TV apps may sign in
 * to this OpenAlgo with a code, whether they may trade, and who may name a
 * device's real address.
 *
 * The settings live in the database, never in .env, and take effect at once:
 * no restart, on the web and on the live feed. Device sign-in is off on a
 * fresh install and after an upgrade until it is turned on here. Turning it
 * off signs no device out; they work again when it is turned back on.
 *
 * Design: docs/prd/device-auth.md, "Configuration".
 */

const FIELDS: (keyof DeviceSignInSettings)[] = [
  'enabled',
  'write_enabled',
  'trusted_proxies',
  'client_ip_header',
]

export const SAVED = 'Saved. It applies now; nothing needs a restart.'
const LOAD_FAILED = 'The device sign-in settings could not be read.'
const SAVE_FAILED = 'The device sign-in settings could not be saved.'

function changes(
  from: DeviceSignInSettings,
  to: DeviceSignInSettings
): Partial<DeviceSignInSettings> {
  const out: Partial<DeviceSignInSettings> = {}
  for (const name of FIELDS) {
    if (from[name] !== to[name]) Object.assign(out, { [name]: to[name] })
  }
  return out
}

interface Refusal {
  field: keyof DeviceSignInSettings | null
  message: string
}

function refusalOf(error: unknown, fallback = SAVE_FAILED): Refusal {
  const data = (error as { response?: { data?: { field?: unknown; message?: unknown } } })?.response
    ?.data
  const field = FIELDS.find((name) => name === data?.field) ?? null
  const message = typeof data?.message === 'string' && data.message ? data.message : fallback
  return { field, message }
}

function devicesPhrase(count: number | null): string {
  if (count === null) return ''
  if (count === 0) return ' No device of yours is signed in now.'
  return count === 1
    ? ' 1 device of yours is signed in now.'
    : ` ${count} devices of yours are signed in now.`
}

function Status({ data }: { data: DeviceSignInResponse }) {
  const { state } = data
  if (state.ready) {
    return (
      <p data-testid="device-sign-in-status" className="text-sm">
        {`On. The OpenAlgo mobile and TV apps can sign in with a code.${devicesPhrase(state.active_devices)}`}
      </p>
    )
  }
  if (state.reason === 'turned_off') {
    return (
      <p data-testid="device-sign-in-status" className="text-sm">
        Off. No device can sign in, and signed-in devices are refused on the API and the live feed
        until you turn it back on. Nothing is signed out.
      </p>
    )
  }
  const why = !state.pepper_ok
    ? 'API_KEY_PEPPER in .env is shorter than 32 characters, which device sign-in needs.'
    : 'its signing key or tables could not be prepared. The OpenAlgo log has the details; fix the cause, then turn it on again here.'
  return (
    <p data-testid="device-sign-in-status" className="text-sm text-destructive">
      {`Not ready: ${why}`}
    </p>
  )
}

function badgeOf(data: DeviceSignInResponse): {
  label: string
  variant: 'default' | 'secondary' | 'destructive'
} {
  if (data.state.ready) return { label: 'On', variant: 'default' }
  if (data.state.reason === 'turned_off') return { label: 'Off', variant: 'secondary' }
  return { label: 'Not ready', variant: 'destructive' }
}

export default function DeviceSignIn() {
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [data, setData] = useState<DeviceSignInResponse | null>(null)
  const [pending, setPending] = useState<DeviceSignInSettings | null>(null)
  const [saving, setSaving] = useState(false)
  const [refusal, setRefusal] = useState<Refusal | null>(null)
  const [advancedOpen, setAdvancedOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await adminApi.getDeviceSignIn()
      setData(res)
      setPending(res.settings)
      setRefusal(null)
      setLoadError(null)
    } catch (error) {
      setLoadError(refusalOf(error, LOAD_FAILED).message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const set = (patch: Partial<DeviceSignInSettings>) => {
    if (!pending) return
    setPending({ ...pending, ...patch })
    setRefusal(null)
  }

  const payload = data && pending ? changes(data.settings, pending) : {}
  const dirty = Object.keys(payload).length > 0

  const save = async () => {
    if (!dirty) return
    setSaving(true)
    try {
      const res = await adminApi.updateDeviceSignIn(payload)
      setData(res)
      setPending(res.settings)
      setRefusal(null)
      showToast.success(SAVED, 'admin')
    } catch (error) {
      const found = refusalOf(error)
      setRefusal(found)
      if (found.field === 'trusted_proxies' || found.field === 'client_ip_header') {
        setAdvancedOpen(true)
      }
      showToast.error(found.message, 'admin')
    } finally {
      setSaving(false)
    }
  }

  if (loading && !data) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="h-8 w-8 animate-spin text-primary" aria-hidden="true" />
        <span className="sr-only">Loading</span>
      </div>
    )
  }

  const badge = data ? badgeOf(data) : null
  const fieldError = (name: keyof DeviceSignInSettings) =>
    refusal?.field === name ? (
      <p role="alert" className="text-xs text-destructive">
        {refusal.message}
      </p>
    ) : null

  return (
    <div className="py-6 space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <Link to="/admin">
            <Button variant="ghost" size="sm">
              <ArrowLeft className="h-4 w-4 mr-1" aria-hidden="true" /> Back
            </Button>
          </Link>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <MonitorSmartphone className="h-6 w-6" aria-hidden="true" /> Device sign-in
          </h1>
        </div>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <RefreshCw className="h-4 w-4 mr-1" aria-hidden="true" /> Refresh
        </Button>
      </div>

      <p className="text-muted-foreground max-w-3xl">
        The OpenAlgo mobile and TV apps sign in to this OpenAlgo with a short code instead of your
        API key. You approve each sign-in on this web, and see and sign out every device on{' '}
        <Link to="/devices" className="font-medium underline">
          Connected devices
        </Link>
        . Your API key keeps working exactly as before.
      </p>

      {loadError && (
        <Alert variant="destructive">
          <AlertDescription>{loadError}</AlertDescription>
        </Alert>
      )}

      {data && pending && badge && (
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between flex-wrap gap-3">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <Power className="h-5 w-5" aria-hidden="true" />
                  <h2>Settings</h2>
                </CardTitle>
                <CardDescription>
                  Stored in OpenAlgo's database and applied at once, on the web and on the live
                  feed. Nothing needs a restart or a change to .env.
                </CardDescription>
              </div>
              <Badge variant={badge.variant}>{badge.label}</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-5">
            <Status data={data} />

            <div className="flex items-start justify-between gap-4 border-t pt-4">
              <div>
                <Label htmlFor="device-sign-in-enabled" className="text-sm font-medium">
                  Device sign-in
                </Label>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Off stops new sign-ins and makes the API and the live feed refuse device tokens.
                  Devices already signed in are not signed out: they work again when you turn it
                  back on.
                </p>
              </div>
              <Switch
                id="device-sign-in-enabled"
                checked={pending.enabled}
                onCheckedChange={(v) => set({ enabled: v })}
              />
            </div>

            <div className="flex items-start justify-between gap-4">
              <div>
                <Label htmlFor="device-sign-in-trading" className="text-sm font-medium">
                  Allow devices to trade
                </Label>
                <p className="text-xs text-muted-foreground mt-0.5">
                  On: a device may be given Trading, which you tick for each device when you approve
                  it. Off: devices can read market data and your account only, and none can place
                  orders.
                </p>
              </div>
              <Switch
                id="device-sign-in-trading"
                checked={pending.write_enabled}
                onCheckedChange={(v) => set({ write_enabled: v })}
              />
            </div>

            <Collapsible
              open={advancedOpen}
              onOpenChange={setAdvancedOpen}
              className="border-t pt-4"
            >
              <CollapsibleTrigger asChild>
                <Button variant="ghost" size="sm" className="px-0">
                  {advancedOpen ? (
                    <ChevronDown className="h-4 w-4 mr-1" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-4 w-4 mr-1" aria-hidden="true" />
                  )}
                  Advanced
                </Button>
              </CollapsibleTrigger>
              <CollapsibleContent className="space-y-5 pt-3">
                <p className="text-xs text-muted-foreground">
                  The approval page says whether a sign-in came from your own network from the
                  device's real address. Behind a reverse proxy, OpenAlgo learns it from that proxy,
                  so it must know which proxy to believe.
                </p>
                <div className="space-y-1.5">
                  <Label htmlFor="device-trusted-proxies" className="text-sm font-medium">
                    Trusted proxies
                  </Label>
                  <Input
                    id="device-trusted-proxies"
                    value={pending.trusted_proxies}
                    onChange={(e) => set({ trusted_proxies: e.target.value })}
                    placeholder={data.defaults.trusted_proxies}
                    aria-invalid={refusal?.field === 'trusted_proxies' || undefined}
                  />
                  {fieldError('trusted_proxies')}
                  <p className="text-xs text-muted-foreground">
                    Who may tell OpenAlgo a device's real address. <code>local</code> (the default)
                    is a reverse proxy on this machine, the official nginx setup.{' '}
                    <code>{data.state.docker_trusted}</code> is for Docker behind the host's nginx.
                    Further IP addresses or CIDR ranges may follow, separated by commas.{' '}
                    <code>none</code> trusts nobody.
                  </p>
                  {data.state.docker_gateway_untrusted && (
                    <Alert variant="warning">
                      <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                      <AlertDescription>
                        {`OpenAlgo runs in a container, and every connection arrives from its gateway ${data.state.docker_gateway_untrusted}, which is not trusted: every approval then counts as coming from a different network. If the host's nginx is in front of this container, trust it with ${data.state.docker_trusted}.`}
                        <Button
                          variant="outline"
                          size="sm"
                          className="mt-2"
                          onClick={() => set({ trusted_proxies: data.state.docker_trusted })}
                        >
                          {`Use ${data.state.docker_trusted}`}
                        </Button>
                      </AlertDescription>
                    </Alert>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="device-client-ip-header" className="text-sm font-medium">
                    Client IP header
                  </Label>
                  <Input
                    id="device-client-ip-header"
                    value={pending.client_ip_header}
                    onChange={(e) => set({ client_ip_header: e.target.value })}
                    placeholder={data.defaults.client_ip_header}
                    aria-invalid={refusal?.field === 'client_ip_header' || undefined}
                  />
                  {fieldError('client_ip_header')}
                  <p className="text-xs text-muted-foreground">
                    The one header that proxy sets with the device's address. The official nginx
                    sets <code>X-Real-IP</code> (the default). A tunnel or proxy on this machine
                    that appends to <code>X-Forwarded-For</code> instead (OpenAlgo's ngrok tunnel,
                    cloudflared, Caddy): <code>X-Forwarded-For</code>. <code>CF-Connecting-IP</code>{' '}
                    or <code>True-Client-IP</code> only when every request reaches your nginx
                    through that CDN.
                  </p>
                </div>
              </CollapsibleContent>
            </Collapsible>

            {refusal &&
              refusal.field !== 'trusted_proxies' &&
              refusal.field !== 'client_ip_header' && (
                <Alert variant="destructive">
                  <AlertDescription>{refusal.message}</AlertDescription>
                </Alert>
              )}

            <div className="flex items-center justify-between pt-2 border-t">
              <div className="text-xs text-muted-foreground">
                {dirty ? 'Unsaved changes' : 'No pending changes'}
              </div>
              <div className="flex gap-2">
                {dirty && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setPending(data.settings)
                      setRefusal(null)
                    }}
                    disabled={saving}
                  >
                    Discard
                  </Button>
                )}
                <Button size="sm" onClick={save} disabled={!dirty || saving}>
                  {saving ? (
                    <Loader2 className="h-4 w-4 mr-1 animate-spin" aria-hidden="true" />
                  ) : (
                    <Save className="h-4 w-4 mr-1" aria-hidden="true" />
                  )}
                  Save changes
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

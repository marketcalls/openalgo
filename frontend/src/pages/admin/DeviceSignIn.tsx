import { AlertTriangle, ChevronDown, ChevronRight, Loader2, RefreshCw, Save } from 'lucide-react'
import type * as React from 'react'
import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { adminApi } from '@/api/admin'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'
import type { DeviceSignInResponse, DeviceSignInSettings } from '@/types/admin'
import { showToast } from '@/utils/toast'
import { AdminBand, AdminPage, AdminPanel, BAND_BUTTON, BackToAdmin, RULE } from './AdminParts'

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
      <p data-testid="device-sign-in-status" className="text-foreground text-sm leading-5">
        {`On. The OpenAlgo mobile and TV apps can sign in with a code.${devicesPhrase(state.active_devices)}`}
      </p>
    )
  }
  if (state.reason === 'turned_off') {
    return (
      <p data-testid="device-sign-in-status" className="text-foreground text-sm leading-5">
        Off. No device can sign in, and signed-in devices are refused on the API and the live feed
        until you turn it back on. Nothing is signed out.
      </p>
    )
  }
  const why = !state.pepper_ok
    ? 'API_KEY_PEPPER in .env is shorter than 32 characters, which device sign-in needs.'
    : 'its signing key or tables could not be prepared. The OpenAlgo log has the details; fix the cause, then turn it on again here.'
  return (
    <p data-testid="device-sign-in-status" className="text-loss text-sm leading-5">
      {`Not ready: ${why}`}
    </p>
  )
}

function badgeOf(data: DeviceSignInResponse): {
  label: string
  variant: 'status-done' | 'status-off' | 'status-failed'
} {
  if (data.state.ready) return { label: 'On', variant: 'status-done' }
  if (data.state.reason === 'turned_off') return { label: 'Off', variant: 'status-off' }
  return { label: 'Not ready', variant: 'status-failed' }
}

/**
 * One setting on its own hairline: the label, what it does, then its switch. From 1024 the
 * three sit in columns; below that the switch stays at the right of the label.
 */
function SettingRow({
  id,
  label,
  description,
  checked,
  onCheckedChange,
}: {
  id: string
  label: string
  description: string
  checked: boolean
  onCheckedChange: (checked: boolean) => void
}) {
  return (
    <div className="border-grid grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1 border-b px-(--card-pad) py-3 lg:grid-cols-[232px_minmax(0,536px)_auto]">
      <Label
        htmlFor={id}
        className="text-foreground col-start-1 row-start-1 text-sm leading-5 font-medium"
      >
        {label}
      </Label>
      <p className="text-text-2 col-span-2 col-start-1 row-start-2 text-xs leading-4 lg:col-span-1 lg:col-start-2 lg:row-start-1">
        {description}
      </p>
      <Switch
        id={id}
        checked={checked}
        onCheckedChange={onCheckedChange}
        className="col-start-2 row-start-1 mt-0.5 lg:col-start-3"
      />
    </div>
  )
}

/** A field under Advanced: the label at the left from 1024, the input and its notes beside it. */
function FieldRow({
  id,
  label,
  children,
}: {
  id?: string
  label?: string
  children: React.ReactNode
}) {
  return (
    <div className="grid grid-cols-1 gap-x-4 gap-y-1.5 px-(--card-pad) py-3 lg:grid-cols-[232px_minmax(0,1fr)]">
      {label ? (
        <Label
          htmlFor={id}
          className="text-foreground self-start text-sm leading-5 font-medium lg:pt-1.5"
        >
          {label}
        </Label>
      ) : null}
      <div className="min-w-0 space-y-1.5 lg:col-start-2 lg:max-w-[536px]">{children}</div>
    </div>
  )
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

  const firstLoad = loading && !data

  const badge = data ? badgeOf(data) : null
  const fieldError = (name: keyof DeviceSignInSettings) =>
    refusal?.field === name ? (
      <p role="alert" className="text-loss text-xs leading-4">
        {refusal.message}
      </p>
    ) : null

  return (
    <AdminPage
      title="Device sign-in"
      aria-busy={loading || undefined}
      // The first load blocks the page, so nothing is acted on before the data arrives; a
      // refresh leaves the page usable.
      inert={firstLoad || undefined}
    >
      <AdminBand
        back={<BackToAdmin />}
        description={
          <p className="max-w-[60rem]">
            The OpenAlgo mobile and TV apps sign in to this OpenAlgo with a short code instead of
            your API key. You approve each sign-in on this web, and see and sign out every device on{' '}
            <Link
              to="/devices"
              className="text-foreground font-medium underline underline-offset-2"
            >
              Connected devices
            </Link>
            . Your API key keeps working exactly as before.
          </p>
        }
        actions={
          <Button variant="outline" className={BAND_BUTTON} onClick={load} disabled={loading}>
            <RefreshCw
              className={cn(loading && 'animate-spin motion-reduce:animate-none')}
              aria-hidden="true"
            />
            Refresh
          </Button>
        }
      />

      {loadError && (
        <div className={cn('border-b border-line p-3 xl:p-4', RULE)}>
          <Alert variant="destructive">
            <AlertDescription>{loadError}</AlertDescription>
          </Alert>
        </div>
      )}

      {firstLoad ? (
        <div className={cn('border-b border-line', RULE)}>
          <span className="sr-only">Loading</span>
          <div aria-hidden="true" className="space-y-3 p-3 xl:p-4">
            <Skeleton className="h-5 w-24" />
            <Skeleton className="h-4 w-full max-w-xl" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        </div>
      ) : null}

      {data && pending && badge && (
        <AdminPanel
          title={<h2>Settings</h2>}
          actions={
            <Badge variant={badge.variant} className="bg-raised px-2 py-0.5">
              {badge.label}
            </Badge>
          }
          className={cn('border-b border-line', RULE)}
        >
          <div className={cn('border-grid space-y-1 border-b px-(--card-pad) py-3')}>
            <p className="text-text-2 text-xs leading-4">
              Stored in OpenAlgo's database and applied at once, on the web and on the live feed.
              Nothing needs a restart or a change to .env.
            </p>
            <Status data={data} />
          </div>

          <SettingRow
            id="device-sign-in-enabled"
            label="Device sign-in"
            description="Off stops new sign-ins and makes the API and the live feed refuse device tokens. Devices already signed in are not signed out: they work again when you turn it back on."
            checked={pending.enabled}
            onCheckedChange={(v) => set({ enabled: v })}
          />

          <SettingRow
            id="device-sign-in-trading"
            label="Allow devices to trade"
            description="On: a device may be given Trading, which you tick for each device when you approve it. Off: devices can read market data and your account only, and none can place orders."
            checked={pending.write_enabled}
            onCheckedChange={(v) => set({ write_enabled: v })}
          />

          <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen}>
            <div className="border-grid border-b px-(--card-pad) py-1.5">
              <CollapsibleTrigger asChild>
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-text-2 -ml-2 data-[state=open]:bg-transparent max-md:h-11"
                >
                  {advancedOpen ? (
                    <ChevronDown aria-hidden="true" />
                  ) : (
                    <ChevronRight aria-hidden="true" />
                  )}
                  Advanced
                </Button>
              </CollapsibleTrigger>
            </div>
            <CollapsibleContent className="border-grid border-b">
              <FieldRow>
                <p className="text-text-2 text-xs leading-4">
                  The approval page says whether a sign-in came from your own network from the
                  device's real address. Behind a reverse proxy, OpenAlgo learns it from that proxy,
                  so it must know which proxy to believe.
                </p>
              </FieldRow>
              <FieldRow id="device-trusted-proxies" label="Trusted proxies">
                <Input
                  id="device-trusted-proxies"
                  value={pending.trusted_proxies}
                  onChange={(e) => set({ trusted_proxies: e.target.value })}
                  placeholder={data.defaults.trusted_proxies}
                  aria-invalid={refusal?.field === 'trusted_proxies' || undefined}
                  className="h-11 font-mono md:h-8 lg:max-w-[300px]"
                />
                {fieldError('trusted_proxies')}
                <p className="text-text-2 text-xs leading-4">
                  Who may tell OpenAlgo a device's real address.{' '}
                  <code className="font-mono">local</code> (the default) is a reverse proxy on this
                  machine, the official nginx setup.{' '}
                  <code className="font-mono">{data.state.docker_trusted}</code> is for Docker
                  behind the host's nginx. Further IP addresses or CIDR ranges may follow, separated
                  by commas. <code className="font-mono">none</code> trusts nobody.
                </p>
                {data.state.docker_gateway_untrusted && (
                  <Alert variant="warning">
                    <AlertTriangle aria-hidden="true" />
                    <AlertDescription>
                      {`OpenAlgo runs in a container, and every connection arrives from its gateway ${data.state.docker_gateway_untrusted}, which is not trusted: every approval then counts as coming from a different network. If the host's nginx is in front of this container, trust it with ${data.state.docker_trusted}.`}
                      <Button
                        variant="outline"
                        size="sm"
                        className="mt-2 flex w-fit max-md:h-11"
                        onClick={() => set({ trusted_proxies: data.state.docker_trusted })}
                      >
                        {`Use ${data.state.docker_trusted}`}
                      </Button>
                    </AlertDescription>
                  </Alert>
                )}
              </FieldRow>
              <FieldRow id="device-client-ip-header" label="Client IP header">
                <Input
                  id="device-client-ip-header"
                  value={pending.client_ip_header}
                  onChange={(e) => set({ client_ip_header: e.target.value })}
                  placeholder={data.defaults.client_ip_header}
                  aria-invalid={refusal?.field === 'client_ip_header' || undefined}
                  className="h-11 font-mono md:h-8 lg:max-w-[300px]"
                />
                {fieldError('client_ip_header')}
                <p className="text-text-2 text-xs leading-4">
                  The one header that proxy sets with the device's address. The official nginx sets{' '}
                  <code className="font-mono">X-Real-IP</code> (the default). A tunnel or proxy on
                  this machine that appends to <code className="font-mono">X-Forwarded-For</code>{' '}
                  instead (OpenAlgo's ngrok tunnel, cloudflared, Caddy):{' '}
                  <code className="font-mono">X-Forwarded-For</code>.{' '}
                  <code className="font-mono">CF-Connecting-IP</code> or{' '}
                  <code className="font-mono">True-Client-IP</code> only when every request reaches
                  your nginx through that CDN.
                </p>
              </FieldRow>
            </CollapsibleContent>
          </Collapsible>

          {refusal &&
            refusal.field !== 'trusted_proxies' &&
            refusal.field !== 'client_ip_header' && (
              <div className="border-grid border-b px-(--card-pad) py-3">
                <Alert variant="destructive">
                  <AlertDescription>{refusal.message}</AlertDescription>
                </Alert>
              </div>
            )}

          <div className="flex min-h-12 flex-wrap items-center justify-between gap-2 px-(--card-pad) py-2">
            <div className="text-text-2 text-xs leading-4">
              {dirty ? 'Unsaved changes' : 'No pending changes'}
            </div>
            <div className="flex gap-2">
              {dirty && (
                <Button
                  variant="ghost"
                  className="h-11 md:h-8"
                  onClick={() => {
                    setPending(data.settings)
                    setRefusal(null)
                  }}
                  disabled={saving}
                >
                  Discard
                </Button>
              )}
              <Button className="h-11 md:h-8" onClick={save} disabled={!dirty || saving}>
                {saving ? (
                  <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
                ) : (
                  <Save aria-hidden="true" />
                )}
                Save changes
              </Button>
            </div>
          </div>
        </AdminPanel>
      )}
    </AdminPage>
  )
}

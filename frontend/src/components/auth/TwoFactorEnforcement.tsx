import { Loader2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { webClient } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

// Hairlines turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'
const ROW = `flex min-h-14 items-center justify-between gap-4 border-t border-line px-(--card-pad) py-3 ${RULE}`
// The switch is drawn 16 x 28; invisible padding takes its hit area to 44 on a
// phone and 36 from 768.
const SWITCH_HIT =
  'relative after:absolute after:-inset-x-2 after:-inset-y-3.5 md:after:-inset-x-1 md:after:-inset-y-2.5'

interface TwoFactorStatus {
  totp_enabled: boolean
  totp_required_for_login: boolean
  totp_required_for_mcp: boolean
  totp_required_for_password_reset: boolean
  last_totp_verified_at: string | null
}

type PurposeKey =
  | 'totp_required_for_login'
  | 'totp_required_for_mcp'
  | 'totp_required_for_password_reset'

const PURPOSES: { key: PurposeKey; label: string; help: string }[] = [
  {
    key: 'totp_required_for_login',
    label: 'Dashboard sign-in',
    help: 'Require a 6-digit code after password on every login.',
  },
  {
    key: 'totp_required_for_mcp',
    label: 'Remote MCP authorization',
    help: 'Require a fresh code at the OAuth consent screen when an MCP client requests order-placement scope.',
  },
  {
    key: 'totp_required_for_password_reset',
    label: 'Password reset',
    help: 'Disable the email reset path; force the authenticator app for every password reset.',
  },
]

export default function TwoFactorEnforcement() {
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [status, setStatus] = useState<TwoFactorStatus | null>(null)
  const [draft, setDraft] = useState<Omit<TwoFactorStatus, 'last_totp_verified_at'>>({
    totp_enabled: false,
    totp_required_for_login: false,
    totp_required_for_mcp: false,
    totp_required_for_password_reset: false,
  })
  const [totpCode, setTotpCode] = useState('')
  // Each switch takes its row's label as its name, and the label toggles it.
  const switchId = useId()

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time 2FA status load on mount; fetchStatus has no reactive inputs
  useEffect(() => {
    fetchStatus()
  }, [])

  const fetchStatus = async () => {
    setLoading(true)
    try {
      const r = await webClient.get<TwoFactorStatus & { status?: string }>('/auth/2fa/status')
      setStatus(r.data)
      setDraft({
        totp_enabled: r.data.totp_enabled,
        totp_required_for_login: r.data.totp_required_for_login,
        totp_required_for_mcp: r.data.totp_required_for_mcp,
        totp_required_for_password_reset: r.data.totp_required_for_password_reset,
      })
    } catch {
      showToast.error('Failed to load 2FA settings', 'system')
    } finally {
      setLoading(false)
    }
  }

  const isDirty =
    !!status &&
    (draft.totp_enabled !== status.totp_enabled ||
      draft.totp_required_for_login !== status.totp_required_for_login ||
      draft.totp_required_for_mcp !== status.totp_required_for_mcp ||
      draft.totp_required_for_password_reset !== status.totp_required_for_password_reset)

  const allOn =
    draft.totp_enabled &&
    draft.totp_required_for_login &&
    draft.totp_required_for_mcp &&
    draft.totp_required_for_password_reset

  const setMaster = (enabled: boolean) => {
    setDraft((prev) =>
      enabled
        ? { ...prev, totp_enabled: true }
        : {
            totp_enabled: false,
            totp_required_for_login: false,
            totp_required_for_mcp: false,
            totp_required_for_password_reset: false,
          }
    )
  }

  const setAll = (on: boolean) => {
    setDraft({
      totp_enabled: on,
      totp_required_for_login: on,
      totp_required_for_mcp: on,
      totp_required_for_password_reset: on,
    })
  }

  const setPurpose = (key: PurposeKey, value: boolean) => {
    setDraft((prev) => ({ ...prev, [key]: value }))
  }

  const handleSave = async () => {
    if (!totpCode || totpCode.length !== 6) {
      showToast.error('Enter your 6-digit authenticator code to confirm.', 'system')
      return
    }
    setSaving(true)
    try {
      const body = { ...draft, totp_code: totpCode }
      await webClient.post('/auth/2fa/configure', body)
      showToast.success('2FA settings updated.', 'system')
      setTotpCode('')
      await fetchStatus()
    } catch (err: unknown) {
      const message =
        (err as { response?: { data?: { message?: string } } })?.response?.data?.message ||
        'Failed to update 2FA settings.'
      showToast.error(message, 'system')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div aria-hidden="true" className={cn('space-y-3 border-b border-line p-3 xl:p-4', RULE)}>
        <Skeleton className="h-4 w-32" />
        <Skeleton className="h-3 w-full max-w-md" />
        <Skeleton className="h-9 w-full" />
      </div>
    )
  }

  return (
    <Card className="border-0 border-b">
      <CardHeader>
        <CardTitle>2FA Enforcement</CardTitle>
      </CardHeader>
      <CardContent className="p-0">
        <CardDescription className="p-(--card-pad)">
          Choose where 2FA is required. Default is off — when on, pick which purposes.
        </CardDescription>
        {/* Master switch */}
        <div className={ROW}>
          <div className="flex-1">
            <Label htmlFor={`${switchId}-enabled`} className="font-semibold">
              Enable 2FA
            </Label>
            <p className="mt-0.5 text-xs leading-4 text-text-2">
              Master switch. When off, every per-purpose toggle below is ignored and the install
              behaves as it did before this feature.
            </p>
          </div>
          <Switch
            id={`${switchId}-enabled`}
            checked={draft.totp_enabled}
            onCheckedChange={setMaster}
            className={SWITCH_HIT}
          />
        </div>

        {/* Per-purpose toggles */}
        {draft.totp_enabled ? (
          <div>
            <div className={cn(ROW, 'min-h-10 py-2')}>
              <span className="text-sm font-medium">Apply 2FA to:</span>
              {/* A link-styled action, 24 high in its 40 row; 44 on a phone,
                  with the extra height taken from the row's padding. */}
              <Button
                type="button"
                variant="link"
                size="xs"
                className="-mr-1 max-md:-my-2.5 max-md:h-11"
                onClick={() => setAll(!allOn)}
              >
                {allOn ? 'Clear all' : 'Select all'}
              </Button>
            </div>
            {PURPOSES.map((p) => (
              <div key={p.key} className={cn(ROW, 'md:pl-[calc(var(--card-pad)+16px)]')}>
                <div className="flex-1">
                  <Label htmlFor={`${switchId}-${p.key}`} className="font-medium">
                    {p.label}
                  </Label>
                  <p className="mt-0.5 text-xs leading-4 text-text-2">{p.help}</p>
                </div>
                <Switch
                  id={`${switchId}-${p.key}`}
                  checked={Boolean(draft[p.key])}
                  onCheckedChange={(v) => setPurpose(p.key, v)}
                  className={SWITCH_HIT}
                />
              </div>
            ))}
          </div>
        ) : null}

        {/* TOTP confirmation */}
        {isDirty ? (
          // An inset box with a warning outline, as the alerts draw theirs.
          <div className="mx-(--card-pad) my-3 space-y-2 rounded-md border border-warning/40 bg-warning-soft p-4">
            <Label htmlFor="confirm-totp" className="text-sm font-semibold">
              Confirm with TOTP code
            </Label>
            <p className="text-xs leading-4 text-text-2">
              Enter the current 6-digit code from your authenticator app to apply this change.
              Required whether you are turning 2FA on or off.
            </p>
            <Input
              id="confirm-totp"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              pattern="[0-9]{6}"
              placeholder="123456"
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
              className="h-11 max-w-xs bg-surface text-center font-mono tracking-widest md:h-9"
            />
            <div className="flex gap-2 pt-1">
              <Button
                size="lg"
                className="h-11 flex-1 md:h-9 md:flex-none"
                onClick={handleSave}
                disabled={saving || totpCode.length !== 6}
              >
                {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                Save 2FA settings
              </Button>
              <Button
                variant="outline"
                size="lg"
                className="h-11 flex-1 md:h-9 md:flex-none"
                onClick={() => {
                  if (status) {
                    setDraft({
                      totp_enabled: status.totp_enabled,
                      totp_required_for_login: status.totp_required_for_login,
                      totp_required_for_mcp: status.totp_required_for_mcp,
                      totp_required_for_password_reset: status.totp_required_for_password_reset,
                    })
                  }
                  setTotpCode('')
                }}
                disabled={saving}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : null}

        {status?.last_totp_verified_at ? (
          <p className={cn('border-t border-line px-(--card-pad) py-2 text-xs text-text-2', RULE)}>
            Last TOTP verification: {new Date(status.last_totp_verified_at).toLocaleString()}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}

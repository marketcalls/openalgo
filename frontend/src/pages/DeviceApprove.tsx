import { CheckCircle2, Loader2, ShieldAlert, Smartphone, XCircle } from 'lucide-react'
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import {
  type Catalogue,
  DevicesApiError,
  devicesApi,
  networkPhrase,
  type PendingRequest,
  type SignInUnavailable,
  signedOutStatus,
  signInOffReason,
  signInUnavailableReason,
  TRADING_SCOPE,
} from '@/api/devices'
import { SignInUnavailableText } from '@/components/devices/SignInOff'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { CodeBoxes } from '@/components/ui/code-boxes'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  formatUserCode,
  normalizeUserCode,
  rememberDeviceCode,
  USER_CODE_LENGTH,
  userCodeCharacters,
} from '@/lib/deviceReturn'
import { useAuthStore } from '@/stores/authStore'

/**
 * The approval page a device's link opens: `/device?user_code=XXXX-XXXX`.
 *
 * Outside the sidebar layout, so it reads well on the phone that just opened
 * the link. It needs an OpenAlgo sign-in, not a broker login. Without an
 * authenticator code (owner decision), five rules protect an approval:
 *
 * 1. a password check within 10 minutes (the confirmation below);
 * 2. Trading is never ticked for the trader;
 * 3. on a different network the code is not shown and must be typed from the
 *    device's own screen, so a link a stranger sent is a dead end;
 * 4. a warning in the error colour on a different network;
 * 5. Connected devices lists every approval with sign-out.
 *
 * The checkboxes and their labels come from the server's catalogue.
 *
 * Design: docs/prd/device-auth.md, "Approval page".
 */

const GONE = 'This code has expired or was already used. Start the sign-in again on your device.'
const LOCKED =
  'Device approvals are locked for 15 minutes after five wrong passwords. Try again later.'
const HTTPS_ONLY =
  'This OpenAlgo keeps your sign-in only over https, so this page cannot sign you in at this address. Open OpenAlgo at its https domain address, and sign the device in with that address too.'
const FAILED = 'That did not work. Try again in a moment.'

/** Where the code that found the request came from. */
type CodeSource = 'link' | 'typed'

type Phase =
  | { kind: 'loading' }
  | { kind: 'notice'; message: string; tone: 'error' | 'info' }
  | { kind: 'unavailable'; reason: SignInUnavailable }
  | { kind: 'enter'; catalogue: Catalogue; error: string | null }
  | {
      kind: 'request'
      catalogue: Catalogue
      request: PendingRequest
      code: string
      source: CodeSource
    }
  | { kind: 'done'; message: string }
  | { kind: 'denied'; message: string }

const TOTP_LENGTH = 6

function digits(raw: string): string {
  return raw.replace(/\D/g, '').slice(0, TOTP_LENGTH)
}

function DeviceCodeBoxes({
  id,
  value,
  onChange,
}: {
  id: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <CodeBoxes
      id={id}
      labelledBy={`${id}-label`}
      length={USER_CODE_LENGTH}
      groupSize={USER_CODE_LENGTH / 2}
      value={value}
      onChange={onChange}
      keep={userCodeCharacters}
    />
  )
}

function ago(seconds: number): string {
  if (seconds < 60) return `${seconds} ${seconds === 1 ? 'second' : 'seconds'} ago`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'} ago`
}

function errorOf(error: unknown): DevicesApiError {
  return error instanceof DevicesApiError ? error : new DevicesApiError(FAILED, 0)
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-background flex items-start sm:items-center justify-center px-4 py-8">
      <Card className="w-full max-w-lg shadow-lg">{children}</Card>
    </div>
  )
}

export default function DeviceApprove() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const linkCode = params.get('user_code')
  const username = useAuthStore((s) => s.user?.username)
  const [phase, setPhase] = useState<Phase>({ kind: 'loading' })
  const started = useRef(false)

  /** A browser with no OpenAlgo sign-in: keep the code and sign in, unless that cannot work. */
  const sendToLogin = useCallback(async () => {
    const status = await signedOutStatus()
    if (window.location.protocol === 'http:' && status.sessionNeedsHttps) {
      setPhase({ kind: 'notice', message: HTTPS_ONLY, tone: 'error' })
      return
    }
    if (linkCode) rememberDeviceCode(linkCode)
    navigate('/login', { replace: true })
  }, [linkCode, navigate])

  const look = useCallback(
    async (catalogue: Catalogue, code: string, source: CodeSource) => {
      try {
        const request = await devicesApi.lookup(formatUserCode(code))
        setPhase({ kind: 'request', catalogue, request, code, source })
      } catch (cause) {
        const error = errorOf(cause)
        if (error.status === 401) {
          await sendToLogin()
        } else if (source === 'typed' && error.reason === 'gone') {
          setPhase({ kind: 'enter', catalogue, error: GONE })
        } else {
          setPhase({
            kind: 'notice',
            message: error.reason === 'gone' ? GONE : error.message,
            tone: 'error',
          })
        }
      }
    },
    [sendToLogin]
  )

  // react-doctor-disable-next-line react-doctor/no-set-state-after-await-in-effect -- started.current lets the async body run once per mount, so no second run can overlap it and land out of order
  useEffect(() => {
    if (started.current) return
    started.current = true
    const start = async () => {
      if (!username) {
        await sendToLogin()
        return
      }
      // Discovery first: while device sign-in is off there is nothing to
      // approve, and an older server has no session API (its 404 would count
      // against this browser's address).
      const off = await signInOffReason()
      if (off) {
        setPhase({ kind: 'unavailable', reason: off })
        return
      }
      let catalogue: Catalogue
      try {
        catalogue = await devicesApi.catalogue()
      } catch (cause) {
        const error = errorOf(cause)
        if (error.status === 401) {
          await sendToLogin()
        } else if (error.status === 404) {
          const reason = (await signInUnavailableReason()) ?? 'unknown'
          setPhase({ kind: 'unavailable', reason })
        } else {
          setPhase({ kind: 'notice', message: error.message, tone: 'error' })
        }
        return
      }
      if (!catalogue.device_auth_enabled) {
        setPhase({ kind: 'unavailable', reason: 'turned_off' })
        return
      }
      const code = normalizeUserCode(linkCode)
      if (!code) {
        setPhase({ kind: 'enter', catalogue, error: null })
        return
      }
      await look(catalogue, code, 'link')
    }
    start()
  }, [username, linkCode, sendToLogin, look])

  if (phase.kind === 'loading') {
    return (
      <Shell>
        <CardContent className="py-12 flex justify-center">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" aria-hidden="true" />
          <span className="sr-only">Loading</span>
        </CardContent>
      </Shell>
    )
  }

  if (phase.kind === 'notice' || phase.kind === 'unavailable') {
    return (
      <Shell>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-xl">
            <Smartphone className="h-5 w-5" aria-hidden="true" />
            Sign in a device
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Alert
            variant={phase.kind === 'notice' && phase.tone === 'error' ? 'destructive' : 'default'}
          >
            <AlertDescription>
              {phase.kind === 'notice' ? (
                phase.message
              ) : (
                <span>
                  <SignInUnavailableText reason={phase.reason} />
                </span>
              )}
            </AlertDescription>
          </Alert>
        </CardContent>
      </Shell>
    )
  }

  if (phase.kind === 'done' || phase.kind === 'denied') {
    const Icon = phase.kind === 'done' ? CheckCircle2 : XCircle
    return (
      <Shell>
        <CardContent className="py-8 space-y-4 text-center">
          <Icon
            className={`mx-auto h-10 w-10 ${phase.kind === 'done' ? 'text-green-600' : 'text-muted-foreground'}`}
            aria-hidden="true"
          />
          <p className="text-base">{phase.message}</p>
          <Button variant="outline" asChild>
            <Link to="/devices">Connected devices</Link>
          </Button>
        </CardContent>
      </Shell>
    )
  }

  if (phase.kind === 'enter') {
    return (
      <EnterCode error={phase.error} onSubmit={(code) => look(phase.catalogue, code, 'typed')} />
    )
  }

  return (
    <RequestView
      key={phase.code}
      catalogue={phase.catalogue}
      request={phase.request}
      code={phase.code}
      source={phase.source}
      onDone={(message) => setPhase({ kind: 'done', message })}
      onDenied={(message) => setPhase({ kind: 'denied', message })}
      onEnded={(message) => setPhase({ kind: 'notice', message, tone: 'error' })}
      onSignedOut={sendToLogin}
    />
  )
}

function EnterCode({
  error,
  onSubmit,
}: {
  error: string | null
  onSubmit: (code: string) => Promise<void>
}) {
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const code = normalizeUserCode(value)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!code) return
    setBusy(true)
    try {
      await onSubmit(code)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Shell>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-xl">
          <Smartphone className="h-5 w-5" aria-hidden="true" />
          Sign in a device
        </CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-2">
            <Label id="device-code-label" htmlFor="device-code">
              Code shown on your device
            </Label>
            <DeviceCodeBoxes id="device-code" value={value} onChange={setValue} />
          </div>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <Button type="submit" className="w-full" disabled={!code || busy}>
            Continue
          </Button>
        </form>
      </CardContent>
    </Shell>
  )
}

interface RequestViewProps {
  catalogue: Catalogue
  request: PendingRequest
  code: string
  source: CodeSource
  onDone: (message: string) => void
  onDenied: (message: string) => void
  onEnded: (message: string) => void
  onSignedOut: () => Promise<void>
}

function RequestView({
  catalogue,
  request,
  code,
  source,
  onDone,
  onDenied,
  onEnded,
  onSignedOut,
}: RequestViewProps) {
  // The boxes: the scopes the device asked for that the catalogue grants now.
  const offered = useMemo(() => {
    const byName = new Map(catalogue.scopes.map((s) => [s.name, s]))
    return request.scopes.flatMap((asked) => {
      const entry = byName.get(asked.name)
      if (!entry?.grantable) return []
      return [
        {
          name: entry.name,
          label: entry.label,
          description: entry.description,
          // Trading is never ticked for the trader, whatever the device asked for.
          ticked: entry.default_ticked && entry.name !== TRADING_SCOPE,
        },
      ]
    })
  }, [catalogue, request])

  const [ticked, setTicked] = useState<Set<string>>(
    () => new Set(offered.filter((s) => s.ticked).map((s) => s.name))
  )
  // These start from the catalogue and then follow the server's answers to this
  // request (a stale password, a lock, a missing key). The catalogue is read
  // once per page and RequestView is keyed by the request code, so no newer
  // catalogue can arrive while they are mounted.
  // react-doctor-disable-next-line react-doctor/no-derived-useState -- seeded once from the catalogue, see above
  const [fresh, setFresh] = useState(catalogue.password_fresh)
  // react-doctor-disable-next-line react-doctor/no-derived-useState -- seeded once from the catalogue, see above
  const [locked, setLocked] = useState(catalogue.approvals_locked)
  // react-doctor-disable-next-line react-doctor/no-derived-useState -- seeded once from the catalogue, see above
  const [hasApiKey, setHasApiKey] = useState(catalogue.has_api_key)
  // react-doctor-disable-next-line react-doctor/no-derived-useState -- seeded once from the catalogue, see above
  const [needsTotp, setNeedsTotp] = useState(catalogue.password_needs_totp)
  const [typed, setTyped] = useState('')
  const [password, setPassword] = useState('')
  const [totp, setTotp] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // On a different network a code from the link is not trusted: the trader
  // types the one the device shows. A code the trader typed to find the
  // request is already that.
  const needsTypedCode = !request.same_network && source === 'link'
  const typedCode = normalizeUserCode(typed)
  const formatted = formatUserCode(code)

  const canApprove =
    !busy &&
    ticked.size > 0 &&
    fresh &&
    !locked &&
    hasApiKey &&
    (!needsTypedCode || typedCode !== null)

  const toggle = (name: string, on: boolean) => {
    setTicked((current) => {
      const next = new Set(current)
      if (on) next.add(name)
      else next.delete(name)
      return next
    })
  }

  const refused = async (cause: unknown) => {
    const failure = errorOf(cause)
    if (failure.status === 401) {
      await onSignedOut()
      return
    }
    switch (failure.reason) {
      case 'gone':
        onEnded(GONE)
        return
      case 'denied':
        onEnded(failure.message)
        return
      case 'code_mismatch':
        setTyped('')
        break
      case 'not_fresh':
        setFresh(false)
        break
      case 'locked':
        setLocked(true)
        break
      case 'no_api_key':
        setHasApiKey(false)
        break
    }
    setError(failure.message)
  }

  const approve = async () => {
    if (!canApprove) return
    setBusy(true)
    setError(null)
    const scopes = offered.map((s) => s.name).filter((name) => ticked.has(name))
    let typedToSend: string | undefined
    if (!request.same_network) {
      typedToSend = needsTypedCode && typedCode ? formatUserCode(typedCode) : formatted
    }
    try {
      const message = await devicesApi.approve(formatted, scopes, typedToSend)
      onDone(message || 'Done. Go back to your device; it signs in within a few seconds.')
    } catch (cause) {
      await refused(cause)
    } finally {
      setBusy(false)
    }
  }

  const deny = async () => {
    setBusy(true)
    setError(null)
    try {
      onDenied((await devicesApi.deny(formatted)) || 'Denied.')
    } catch (cause) {
      await refused(cause)
    } finally {
      setBusy(false)
    }
  }

  const confirm = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setConfirmError(null)
    try {
      await devicesApi.confirmPassword(password, needsTotp ? totp : undefined)
      setFresh(true)
      setPassword('')
      setTotp('')
      setError(null)
    } catch (cause) {
      const failure = errorOf(cause)
      if (failure.status === 401) {
        await onSignedOut()
        return
      }
      if (failure.reason === 'locked') setLocked(true)
      if (failure.reason === 'totp_required') setNeedsTotp(true)
      setConfirmError(failure.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Shell>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-xl">
          <Smartphone className="h-5 w-5" aria-hidden="true" />
          <h1>Sign in a device?</h1>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="space-y-2 text-sm">
          <p>
            {`This request says it is ${request.client_name}, and the device calls itself '${request.device_name}'.`}
          </p>
          {request.same_network ? (
            <p className="text-muted-foreground">
              {`Requested ${ago(request.age_seconds)} from ${request.request_ip}, ${networkPhrase(request.request_network)}, the same network as this browser.`}
            </p>
          ) : (
            <p className="text-muted-foreground">{`Requested ${ago(request.age_seconds)}.`}</p>
          )}
          <p className="text-muted-foreground">
            {request.request_host
              ? `The device used ${request.request_host}.`
              : 'The device used an address this server does not recognise.'}
          </p>
        </div>

        {!request.same_network && (
          <Alert variant="destructive">
            <ShieldAlert className="h-4 w-4" aria-hidden="true" />
            <AlertDescription>
              {`This request came from a different network than this browser (${request.request_ip}, ${networkPhrase(request.request_network)}). If you did not start it yourself on a device in front of you, press Deny.`}
            </AlertDescription>
          </Alert>
        )}

        {request.same_network && request.user_code ? (
          <div className="rounded-lg bg-muted p-4 text-center space-y-1">
            <p className="font-mono text-3xl font-semibold tracking-widest">{request.user_code}</p>
            <p className="text-sm text-muted-foreground">Check that your device shows this code.</p>
          </div>
        ) : null}

        {needsTypedCode && (
          <div className="space-y-2">
            <Label id="typed-code-label" htmlFor="typed-code">
              Type the code your device shows
            </Label>
            <DeviceCodeBoxes id="typed-code" value={typed} onChange={setTyped} />
          </div>
        )}

        <fieldset className="space-y-3">
          <legend className="text-sm font-medium mb-2">What this device may do</legend>
          {offered.map((scope) => (
            <div key={scope.name} className="flex items-start gap-3">
              <Checkbox
                id={`scope-${scope.name}`}
                checked={ticked.has(scope.name)}
                onCheckedChange={(value) => toggle(scope.name, value === true)}
                aria-describedby={`scope-${scope.name}-description`}
                className="mt-0.5"
              />
              <div className="space-y-0.5">
                <Label htmlFor={`scope-${scope.name}`}>{scope.label}</Label>
                <p id={`scope-${scope.name}-description`} className="text-sm text-muted-foreground">
                  {scope.description}
                </p>
              </div>
            </div>
          ))}
          {ticked.size === 0 && (
            <p className="text-sm text-destructive">Tick at least one permission.</p>
          )}
        </fieldset>

        {!hasApiKey && (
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

        {locked && (
          <Alert variant="destructive">
            <AlertDescription>{LOCKED}</AlertDescription>
          </Alert>
        )}

        {!fresh && !locked && (
          <form onSubmit={confirm} className="space-y-3 rounded-lg border p-4">
            <p className="text-sm font-medium">Confirm your password to approve</p>
            <div className="space-y-2">
              <Label htmlFor="confirm-password">Password</Label>
              <Input
                id="confirm-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
            </div>
            {needsTotp && (
              <div className="space-y-2">
                <Label id="confirm-totp-label" htmlFor="confirm-totp">
                  Authenticator code
                </Label>
                <CodeBoxes
                  id="confirm-totp"
                  labelledBy="confirm-totp-label"
                  length={TOTP_LENGTH}
                  value={totp}
                  onChange={setTotp}
                  keep={digits}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                />
              </div>
            )}
            {confirmError && (
              <Alert variant="destructive">
                <AlertDescription>{confirmError}</AlertDescription>
              </Alert>
            )}
            <Button type="submit" variant="secondary" disabled={busy || !password}>
              Confirm password
            </Button>
          </form>
        )}

        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        <p className="text-sm text-muted-foreground">
          Only approve a sign-in you started yourself, just now. Never approve a code someone sent
          you.
        </p>

        <div className="flex gap-2">
          <Button className="flex-1" onClick={approve} disabled={!canApprove}>
            Approve
          </Button>
          <Button variant="outline" className="flex-1" onClick={deny} disabled={busy}>
            Deny
          </Button>
        </div>
      </CardContent>
    </Shell>
  )
}

import {
  CircleAlert,
  CircleCheck,
  CircleX,
  Info,
  ShieldAlert,
  Smartphone,
  TriangleAlert,
} from 'lucide-react'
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
import { MarkTile, PlateTitle, SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import { ACTION, FIELD, FIELD_STACK, FORM_STACK, RULE } from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { CodeBoxes } from '@/components/ui/code-boxes'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import {
  formatUserCode,
  normalizeUserCode,
  rememberDeviceCode,
  USER_CODE_LENGTH,
  userCodeCharacters,
} from '@/lib/deviceReturn'
import { cn } from '@/lib/utils'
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

/**
 * The split every phase shares: the device mark and the title on the plate,
 * the work in the panel. Only the request has a heading of its own; every
 * other phase shows the plain title, as its card did.
 */
function Shell({
  children,
  title,
  plate,
}: {
  children: React.ReactNode
  title?: React.ReactNode
  plate?: React.ReactNode
}) {
  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-4 lg:gap-6">
            <div className="flex items-center gap-3 lg:flex-col lg:items-start lg:gap-6">
              <MarkTile icon={Smartphone} />
              {title ?? <PlateTitle as="div">Sign in a device</PlateTitle>}
            </div>
            {plate}
          </div>
        }
        panel={children}
      />
    </SignInFrame>
  )
}

/** A round 48 mark over the sentence that ends the request. */
function OutcomeMark({ done }: { done: boolean }) {
  const Icon = done ? CircleCheck : CircleX
  return (
    <div
      aria-hidden="true"
      className={cn(
        'flex size-12 items-center justify-center rounded-full',
        done ? 'bg-profit-soft text-profit' : 'border border-line bg-raised text-text-2'
      )}
    >
      <Icon className="size-5" />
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
        <div className="flex justify-center py-12">
          <Spinner size={24} className="text-text-2" />
          <span className="sr-only">Loading</span>
        </div>
      </Shell>
    )
  }

  if (phase.kind === 'notice' || phase.kind === 'unavailable') {
    return (
      <Shell>
        <Alert
          variant={phase.kind === 'notice' && phase.tone === 'error' ? 'destructive' : 'default'}
        >
          {phase.kind === 'notice' && phase.tone === 'error' ? <CircleAlert /> : <Info />}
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
      </Shell>
    )
  }

  if (phase.kind === 'done' || phase.kind === 'denied') {
    return (
      <Shell>
        <div className="flex flex-col items-start gap-4">
          <OutcomeMark done={phase.kind === 'done'} />
          <p className="text-base leading-6 text-foreground">{phase.message}</p>
          <Button variant="outline" className={ACTION} asChild>
            <Link to="/devices">Connected devices</Link>
          </Button>
        </div>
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
      <form onSubmit={submit} className={FORM_STACK}>
        <div className={FIELD_STACK}>
          <Label id="device-code-label" htmlFor="device-code">
            Code shown on your device
          </Label>
          <DeviceCodeBoxes id="device-code" value={value} onChange={setValue} />
        </div>
        {error && (
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <Button type="submit" className={cn(ACTION, 'w-full')} disabled={!code || busy}>
          Continue
        </Button>
      </form>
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
    <Shell
      title={<PlateTitle>Sign in a device?</PlateTitle>}
      plate={
        <div className="flex flex-col gap-6">
          <div className="flex flex-col gap-2 text-base leading-6">
            <p className="text-foreground">
              {`This request says it is ${request.client_name}, and the device calls itself '${request.device_name}'.`}
            </p>
            {request.same_network ? (
              <p className="text-text-2">
                {`Requested ${ago(request.age_seconds)} from ${request.request_ip}, ${networkPhrase(request.request_network)}, the same network as this browser.`}
              </p>
            ) : (
              <p className="text-text-2">{`Requested ${ago(request.age_seconds)}.`}</p>
            )}
            <p className="text-text-2">
              {request.request_host
                ? `The device used ${request.request_host}.`
                : 'The device used an address this server does not recognise.'}
            </p>
          </div>

          {!request.same_network && (
            <Alert variant="destructive">
              <ShieldAlert aria-hidden="true" />
              <AlertDescription>
                {`This request came from a different network than this browser (${request.request_ip}, ${networkPhrase(request.request_network)}). If you did not start it yourself on a device in front of you, press Deny.`}
              </AlertDescription>
            </Alert>
          )}
        </div>
      }
    >
      <div className="flex flex-col gap-5">
        {request.same_network && request.user_code ? (
          <div className="flex flex-col items-center gap-1 rounded-md border border-line bg-raised px-4 py-4 text-center">
            <p className="font-mono text-[1.875rem] leading-9 font-medium tracking-[0.12em] text-foreground">
              {request.user_code}
            </p>
            <p className="text-sm leading-5 text-text-2">Check that your device shows this code.</p>
          </div>
        ) : null}

        {needsTypedCode && (
          <div className={FIELD_STACK}>
            <Label id="typed-code-label" htmlFor="typed-code">
              Type the code your device shows
            </Label>
            <DeviceCodeBoxes id="typed-code" value={typed} onChange={setTyped} />
          </div>
        )}

        <fieldset className="flex flex-col">
          <legend className="mb-2 text-sm leading-5 font-medium text-foreground">
            What this device may do
          </legend>
          <div className="flex flex-col gap-3 max-md:gap-0">
            {offered.map((scope) => (
              // On a phone each permission sits on its own hairline row.
              <div
                key={scope.name}
                className={cn(
                  'flex items-start gap-3 border-line max-md:border-b max-md:py-3 max-md:last:border-b-0',
                  RULE
                )}
              >
                <Checkbox
                  id={`scope-${scope.name}`}
                  checked={ticked.has(scope.name)}
                  onCheckedChange={(value) => toggle(scope.name, value === true)}
                  aria-describedby={`scope-${scope.name}-description`}
                  className="mt-0.5"
                />
                <div className="flex min-w-0 flex-col gap-0.5">
                  <Label htmlFor={`scope-${scope.name}`}>{scope.label}</Label>
                  <p
                    id={`scope-${scope.name}-description`}
                    className="text-xs leading-4 text-text-2"
                  >
                    {scope.description}
                  </p>
                </div>
              </div>
            ))}
          </div>
          {ticked.size === 0 && (
            <p className="mt-2 text-sm leading-5 text-loss">Tick at least one permission.</p>
          )}
        </fieldset>

        {!hasApiKey && (
          <Alert variant="warning">
            <TriangleAlert />
            <AlertDescription>
              Create your API key on the{' '}
              <Link to="/apikey" className="font-medium underline underline-offset-2">
                API Key page
              </Link>{' '}
              first. Your devices use it on the server and never see it.
            </AlertDescription>
          </Alert>
        )}

        {locked && (
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>{LOCKED}</AlertDescription>
          </Alert>
        )}

        {!fresh && !locked && (
          <form
            onSubmit={confirm}
            className="flex flex-col gap-3 rounded-md border border-line p-4"
          >
            <p className="text-sm leading-5 font-medium text-foreground">
              Confirm your password to approve
            </p>
            {/* Without the code boxes the button sits beside the field from 768; with them it
                stays last, so the order a keyboard reaches them matches what the eye sees. */}
            <div
              className={cn(
                'flex flex-col gap-3',
                !needsTotp && 'md:grid md:grid-cols-[minmax(0,1fr)_auto] md:items-end'
              )}
            >
              <div className={FIELD_STACK}>
                <Label htmlFor="confirm-password">Password</Label>
                <Input
                  id="confirm-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  required
                  className={FIELD}
                />
              </div>
              {needsTotp && (
                <div className={FIELD_STACK}>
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
                <Alert variant="destructive" className="md:col-span-2 md:row-start-2">
                  <CircleAlert />
                  <AlertDescription>{confirmError}</AlertDescription>
                </Alert>
              )}
              <Button
                type="submit"
                variant="secondary"
                className={cn(ACTION, 'max-md:w-full', needsTotp && 'self-start')}
                disabled={busy || !password}
              >
                Confirm password
              </Button>
            </div>
          </form>
        )}

        {error && (
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {/* On a phone the caution and the decision stay pinned to the foot of the screen,
            so the warning is in view while the trader decides. While the bar is on the
            page, the page keeps its height clear when it scrolls a control into view, so
            the bar never covers the control that has focus (WCAG 2.4.11). */}
        <div
          className={cn(
            'flex flex-col gap-3 border-line max-md:sticky max-md:bottom-0 max-md:-mx-4 max-md:border-t max-md:bg-surface max-md:px-4 max-md:pt-3 max-md:pb-[calc(0.75rem+env(safe-area-inset-bottom))] max-md:[html:has(&)]:scroll-pb-[calc(9rem+env(safe-area-inset-bottom))]',
            RULE
          )}
        >
          <p className="text-sm leading-5 text-text-2 max-md:text-xs max-md:leading-4">
            Only approve a sign-in you started yourself, just now. Never approve a code someone sent
            you.
          </p>

          <div className="flex gap-2">
            <Button className={cn(ACTION, 'flex-1')} onClick={approve} disabled={!canApprove}>
              Approve
            </Button>
            <Button
              variant="outline"
              className={cn(ACTION, 'flex-1')}
              onClick={deny}
              disabled={busy}
            >
              Deny
            </Button>
          </div>
        </div>
      </div>
    </Shell>
  )
}

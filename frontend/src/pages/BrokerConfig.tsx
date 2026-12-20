import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  BookOpen,
  CircleAlert,
  Info,
  RotateCcw,
  Save,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { type FormEvent, useEffect, useInsertionEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import {
  BrokerConfigError,
  type BrokerEntry,
  type BrokerKeyField,
  type BrokerKeyUpdate,
  brokerConfigApi,
  brokerStatus,
} from '@/api/broker-config'
import { BrokerSwitchConfirm } from '@/components/auth/BrokerSwitchConfirm'
import { PlateTitle, SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import {
  ACTION,
  CAPTION,
  FIELD,
  FIELD_STACK,
  FORM_STACK,
  LEAD,
} from '@/components/sign-in/signInStyles'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { Spinner } from '@/components/ui/page-loader'
import { draftName, type KeyDrafts, partsProblem, typedKey } from '@/lib/brokerKeyParts'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useBrokerStore } from '@/stores/brokerStore'

/**
 * Broker Configuration, as OpenAlgo Desktop has it.
 *
 * One key set per broker, for as many brokers as the trader likes. The
 * server says which keys each broker needs and how that broker names them;
 * the page keeps no broker list of its own. Saved values are shown masked
 * and never returned in full; each key has a separate, empty replacement
 * input, and a blank one keeps what is saved. A key the broker reads as
 * several values joined (5paisa's User Key, User ID and Client Code) gets a
 * box for each value, joined here as the broker reads them. The broker the
 * .env file names keeps its keys there; the server saves them where they
 * belong.
 */

const KEEP_HINT = 'Leave blank to keep the saved value.'

/*
 * The selects take this form's field height and keep bg-background, the
 * plate's own opaque surface, which the readable broker list test pins: the
 * browser paints the open list on the select's ground in its text colour.
 */
const SELECT = cn(FIELD, 'bg-background')

interface KeyInputProps {
  field: BrokerKeyField
  drafts: KeyDrafts
  onChange: (name: string, value: string) => void
}

function FieldInput({ field, drafts, onChange }: KeyInputProps) {
  if (field.parts?.length) return <PartInputs field={field} drafts={drafts} onChange={onChange} />
  const name = draftName(field)
  const id = `broker-field-${field.key}`
  return (
    <div className={FIELD_STACK}>
      <Label htmlFor={id}>
        {field.label}
        {!field.saved && !field.required && (
          <span className="ml-1 font-normal text-text-3">(optional)</span>
        )}
      </Label>
      {field.saved && (
        <p className="-mt-1 text-xs leading-4" data-testid={`saved-${field.key}`}>
          <span className="text-text-2">Saved: </span>
          <code className="font-mono break-all text-foreground">{field.saved}</code>
        </p>
      )}
      <Input
        id={id}
        type={field.secret ? 'password' : 'text'}
        autoComplete="off"
        spellCheck={false}
        value={drafts[name] ?? ''}
        onChange={(e) => onChange(name, e.target.value)}
        placeholder={field.saved ? KEEP_HINT : `Enter ${field.label}`}
        className={FIELD}
      />
      <p className={CAPTION}>
        {field.hint}
        {field.saved ? ` ${KEEP_HINT}` : ''}
      </p>
    </div>
  )
}

/**
 * A key the broker reads as several values: a box for each, named the way the
 * broker names it. The saved key shows under the first, whose value it opens with.
 */
function PartInputs({ field, drafts, onChange }: KeyInputProps) {
  const parts = field.parts ?? []
  return (
    <fieldset className={cn(FORM_STACK, 'min-w-0')}>
      <legend className="sr-only">{field.label}</legend>
      {parts.map((part, i) => {
        const name = draftName(field, i)
        const id = `broker-field-${field.key}-${i}`
        const last = i === parts.length - 1
        return (
          <div key={name} className={FIELD_STACK}>
            <Label htmlFor={id}>
              {part.label}
              {!field.saved && !field.required && (
                <span className="ml-1 font-normal text-text-3">(optional)</span>
              )}
            </Label>
            {i === 0 && field.saved && (
              <p className="-mt-1 text-xs leading-4" data-testid={`saved-${field.key}`}>
                <span className="text-text-2">Saved: </span>
                <code className="font-mono break-all text-foreground">{field.saved}</code>
              </p>
            )}
            <Input
              id={id}
              type={field.secret ? 'password' : 'text'}
              autoComplete="off"
              spellCheck={false}
              value={drafts[name] ?? ''}
              onChange={(e) => onChange(name, e.target.value)}
              placeholder={field.saved ? KEEP_HINT : `Enter ${part.label}`}
              className={FIELD}
            />
            <p className={CAPTION}>
              {part.hint}
              {last && field.saved
                ? ` Leave every box blank to keep the saved ${field.label}.`
                : ''}
            </p>
          </div>
        )
      })}
    </fieldset>
  )
}

export default function BrokerConfig() {
  const navigate = useNavigate()
  const { user, setUser } = useAuthStore()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [selected, setSelected] = useState(() => searchParams.get('broker') ?? '')
  const selectedRef = useRef(selected)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    selectedRef.current = selected
  })
  const [drafts, setDrafts] = useState<KeyDrafts>({})
  // The redirect URL input, prefilled with the URL in use.
  const [redirectDraft, setRedirectDraft] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [confirmForget, setConfirmForget] = useState(false)
  const [confirmNewKeys, setConfirmNewKeys] = useState(false)
  const [forgetting, setForgetting] = useState(false)
  const [planSaving, setPlanSaving] = useState(false)

  const list = useQuery({
    queryKey: ['broker-list'],
    queryFn: brokerConfigApi.list,
    staleTime: 0,
    retry: false,
  })

  useEffect(() => {
    if (list.error instanceof BrokerConfigError && list.error.status === 401) {
      navigate('/login', { replace: true })
    }
  }, [list.error, navigate])

  const brokers = useMemo(
    () => [...(list.data?.brokers ?? [])].sort((a, b) => a.name.localeCompare(b.name)),
    [list.data]
  )
  const broker: BrokerEntry | undefined = brokers.find((b) => b.id === selected)

  // A `?broker=` that names no broker selects nothing.
  useEffect(() => {
    if (list.data && selected && !list.data.brokers.some((b) => b.id === selected)) {
      setSelected('')
    }
  }, [list.data, selected])

  // A different broker starts with empty drafts: nothing typed for one
  // broker is ever saved under another. Done while rendering, so one broker's
  // drafts are never drawn under another's name for a frame.
  const [draftsFor, setDraftsFor] = useState(selected)
  if (draftsFor !== selected) {
    setDraftsFor(selected)
    setDrafts({})
    setMessage(null)
    setError(null)
  }

  // The redirect URL input shows the URL in use for this broker, again
  // after a save changes it. Null until the first render has filled it.
  const savedRedirect = broker?.redirect_url ?? ''
  const [redirectFor, setRedirectFor] = useState<{ selected: string; url: string } | null>(null)
  if (redirectFor?.selected !== selected || redirectFor.url !== savedRedirect) {
    setRedirectFor({ selected, url: savedRedirect })
    setRedirectDraft(savedRedirect)
  }

  // As in OpenAlgo Desktop: the broker's API plan (Fyers Standard or Prime) is
  // saved on its own, at once; it changes how requests are paced, not the session.
  const choosePlan = async (id: string, plan: string) => {
    setPlanSaving(true)
    setMessage(null)
    setError(null)
    try {
      const text = await brokerConfigApi.setRatePlan(id, plan)
      if (selectedRef.current === id) setMessage(text)
      await queryClient.invalidateQueries({ queryKey: ['broker-list'] })
    } catch (e) {
      if (selectedRef.current === id) {
        setError(e instanceof Error ? e.message : 'The API plan was not changed. Try again.')
      }
    } finally {
      setPlanSaving(false)
    }
  }

  const chooseBroker = (id: string) => {
    setSelected(id)
    setSearchParams(id ? { broker: id } : {}, { replace: true })
  }

  const redirectAutomatic = broker?.redirect_url_automatic ?? ''
  const redirectChanged =
    Boolean(broker?.redirect_url) && redirectDraft.trim() !== (broker?.redirect_url ?? '')

  const update = (): BrokerKeyUpdate => {
    const out: BrokerKeyUpdate = {}
    for (const f of broker?.fields ?? []) {
      const v = typedKey(f, drafts)
      if (v) out[f.key] = v
    }
    if (broker?.redirect_url && redirectChanged) {
      // An empty URL, or the automatic one typed in, means automatic.
      const v = redirectDraft.trim()
      out.redirect_url = v === redirectAutomatic ? '' : v
    }
    return out
  }
  const hasChanges = Object.keys(update()).length > 0

  const handleSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!broker) return
    setMessage(null)
    setError(null)
    // A broker's first save needs every required key.
    if (!broker.configured) {
      const missing = broker.fields.find((f) => f.required && !typedKey(f, drafts))
      if (missing) {
        setError(`Enter the ${missing.label} to save ${broker.name}.`)
        return
      }
    }
    // A key in parts is saved whole or not at all.
    for (const f of broker.fields) {
      const problem = partsProblem(f, drafts, broker.name)
      if (problem) {
        setError(problem)
        return
      }
    }
    // New keys for the logged-in broker end its session (a session belongs
    // to the keys it signed in with), so the trader confirms first; a
    // redirect URL alone changes nothing live (FLOW-04).
    const changesKeys = broker.fields.some((f) => typedKey(f, drafts))
    if (broker.active && changesKeys) {
      setConfirmNewKeys(true)
      return
    }
    await saveNow(false)
  }

  const saveNow = async (signOut: boolean) => {
    if (!broker) return
    const forBroker = broker.id
    // The answer is shown only while the same broker is still selected.
    const stillHere = () => selectedRef.current === forBroker
    setSaving(true)
    try {
      const outcome = await brokerConfigApi.save(forBroker, update(), signOut)
      if (outcome.signed_out) endedLocally()
      if (stillHere()) {
        setDrafts({})
        setMessage(outcome.message)
      }
    } catch (err) {
      if (stillHere()) {
        setError(err instanceof Error ? err.message : 'Your keys were not saved. Try again.')
      }
    } finally {
      setSaving(false)
      // Whatever happened, show what the server holds now.
      await queryClient.invalidateQueries({ queryKey: ['broker-list'] })
    }
  }

  // The logged-in broker's session ended here: no broker is logged in now,
  // and the old session's capabilities must not linger (STATE-01).
  const endedLocally = () => {
    useBrokerStore.getState().clearCapabilities()
    if (user) setUser({ ...user, broker: null, isLoggedIn: false })
  }

  const handleForget = async () => {
    if (!broker) return
    setConfirmForget(false)
    setForgetting(true)
    setMessage(null)
    setError(null)
    try {
      const text = await brokerConfigApi.forget(broker.id, broker.active)
      // Forgetting the logged-in broker signed out of it: no broker is
      // logged in now, so the app's pages send the trader to Select Broker.
      if (broker.active) endedLocally()
      setDrafts({})
      setMessage(text)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The broker was not forgotten. Try again.')
    } finally {
      setForgetting(false)
      // Whatever happened, show what the server holds now.
      await queryClient.invalidateQueries({ queryKey: ['broker-list'] })
    }
  }

  if (list.isLoading) {
    return (
      <SignInFrame>
        <div className="flex flex-1 items-center justify-center">
          <Spinner size={32} aria-hidden={false} aria-label="Loading brokers" />
        </div>
      </SignInFrame>
    )
  }

  const optionLabel = (b: BrokerEntry) => {
    const status = brokerStatus(b)
    return status === 'Not Configured' ? b.name : `${b.name} (${status})`
  }

  return (
    <SignInFrame>
      <form onSubmit={handleSave} className="flex flex-1 flex-col">
        <SignInSplit
          head={
            <div className="flex flex-col gap-6">
              <div className="flex flex-col gap-3 lg:gap-4">
                <Link
                  to="/broker"
                  className="inline-flex h-11 w-fit items-center gap-1.5 rounded-sm text-sm leading-5 text-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring lg:h-auto"
                >
                  <ArrowLeft aria-hidden="true" className="size-4" />
                  Back to Select Broker
                </Link>
                <PlateTitle>Broker Configuration</PlateTitle>
                <p className={LEAD}>
                  Save the keys for each broker you use. Keys stay saved per broker, so switching
                  back to a broker needs only a login. One broker is logged in at a time.
                </p>
              </div>

              {list.error &&
                !(list.error instanceof BrokerConfigError && list.error.status === 401) && (
                  <Alert variant="destructive">
                    <CircleAlert />
                    <AlertDescription>
                      {list.error instanceof Error
                        ? list.error.message
                        : 'Could not load your brokers. Try again.'}
                    </AlertDescription>
                  </Alert>
                )}
            </div>
          }
          panelHead={
            <div className="flex flex-col gap-5">
              <div className="flex flex-col gap-1">
                <div className="text-lg leading-7 font-semibold text-foreground">
                  API Credentials
                </div>
                <div className="text-sm leading-5 text-text-2">
                  Choose a broker, then enter the keys from its app.
                </div>
              </div>

              <div className={FIELD_STACK}>
                <Label htmlFor="broker-select">Broker</Label>
                <NativeSelect
                  id="broker-select"
                  className={SELECT}
                  value={selected}
                  onChange={(e) => chooseBroker(e.target.value)}
                >
                  <option value="">Select a broker...</option>
                  {brokers.map((b) => (
                    <option key={b.id} value={b.id}>
                      {optionLabel(b)}
                    </option>
                  ))}
                </NativeSelect>
              </div>

              {broker && (
                <>
                  <div className="flex items-center gap-2">
                    {broker.active ? (
                      <Badge variant="profit">Active</Badge>
                    ) : broker.configured ? (
                      <Badge variant="secondary">Configured</Badge>
                    ) : (
                      <Badge variant="outline">Not Configured</Badge>
                    )}
                  </div>

                  <div
                    className="rounded-md border border-line bg-raised p-3 text-sm leading-5 text-text-2"
                    data-testid="broker-banner"
                  >
                    {broker.banner}
                  </div>

                  {broker.docs_url && (
                    <Button asChild variant="link" size="sm" className="h-11 w-fit p-0 lg:h-auto">
                      <a href={broker.docs_url} target="_blank" rel="noopener noreferrer">
                        <BookOpen aria-hidden="true" />
                        How to get your {broker.name} keys
                      </a>
                    </Button>
                  )}
                </>
              )}
            </div>
          }
          panel={
            broker ? (
              <div className={FORM_STACK}>
                {broker.fields.map((f) => (
                  <FieldInput
                    key={`${broker.id}-${f.key}`}
                    field={f}
                    drafts={drafts}
                    onChange={(name, v) => setDrafts((d) => ({ ...d, [name]: v }))}
                  />
                ))}

                {broker.redirect_url !== null && (
                  <div className={FIELD_STACK}>
                    <Label htmlFor="broker-redirect-url">Redirect URL</Label>
                    <Input
                      id="broker-redirect-url"
                      type="url"
                      spellCheck={false}
                      value={redirectDraft}
                      onChange={(e) => setRedirectDraft(e.target.value)}
                      placeholder={redirectAutomatic}
                      className={cn(FIELD, 'font-mono')}
                    />
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <p className={CAPTION}>
                        {redirectDraft.trim() === '' || redirectDraft.trim() === redirectAutomatic
                          ? 'Automatic: your Host Server URL.'
                          : 'Custom address.'}{' '}
                        {broker.redirect_hint}
                      </p>
                      {redirectDraft.trim() !== redirectAutomatic && (
                        <Button
                          type="button"
                          variant="link"
                          size="sm"
                          className="h-11 p-0 text-xs lg:h-auto"
                          onClick={() => setRedirectDraft(redirectAutomatic)}
                        >
                          <RotateCcw />
                          Use automatic
                        </Button>
                      )}
                    </div>
                  </div>
                )}

                {(broker.rate_plans?.length ?? 0) > 0 && (
                  <div className={FIELD_STACK}>
                    <Label htmlFor="broker-rate-plan">API plan</Label>
                    <NativeSelect
                      id="broker-rate-plan"
                      className={SELECT}
                      value={broker.rate_plan ?? broker.rate_plans?.[0]?.id ?? ''}
                      disabled={planSaving}
                      onChange={(e) => choosePlan(broker.id, e.target.value)}
                    >
                      {broker.rate_plans?.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}
                        </option>
                      ))}
                    </NativeSelect>
                    <p className={CAPTION} data-testid="rate-plan-hint">
                      {
                        broker.rate_plans?.find(
                          (p) => p.id === (broker.rate_plan ?? broker.rate_plans?.[0]?.id)
                        )?.hint
                      }{' '}
                      OpenAlgo paces {broker.name} requests to stay within these limits. It applies
                      at once and does not sign you out.
                    </p>
                  </div>
                )}

                {message && (
                  <Alert role="status">
                    <Info />
                    <AlertDescription>{message}</AlertDescription>
                  </Alert>
                )}
                {error && (
                  <Alert variant="destructive" role="alert">
                    <CircleAlert />
                    <AlertDescription>{error}</AlertDescription>
                  </Alert>
                )}

                <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                  <Button type="submit" className={ACTION} disabled={saving || !hasChanges}>
                    {saving ? <Spinner /> : <Save />}
                    {saving ? 'Saving...' : 'Save'}
                  </Button>
                  {broker.configured && (
                    <Button
                      type="button"
                      variant="danger-outline"
                      className={ACTION}
                      disabled={forgetting}
                      onClick={() => setConfirmForget(true)}
                    >
                      <Trash2 />
                      Forget this broker
                    </Button>
                  )}
                  {broker.configured && !broker.active && (
                    <Button asChild type="button" variant="ghost" className={ACTION}>
                      <Link to="/broker">Log in</Link>
                    </Button>
                  )}
                </div>
              </div>
            ) : null
          }
        />
      </form>

      <BrokerSwitchConfirm
        from={confirmNewKeys && broker ? broker.name : null}
        to={broker?.name ?? ''}
        cause="new-keys"
        onCancel={() => setConfirmNewKeys(false)}
        onConfirm={() => {
          setConfirmNewKeys(false)
          void saveNow(true)
        }}
      />

      <AlertDialog open={confirmForget} onOpenChange={setConfirmForget}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <TriangleAlert aria-hidden="true" className="size-4 shrink-0 text-warning" />
              Forget {broker?.name}?
            </AlertDialogTitle>
            <AlertDialogDescription asChild>
              <div className="space-y-3">
                {broker?.active && (
                  <p>
                    You are logged in to {broker.name} now. Forgetting it signs you out of{' '}
                    {broker.name} first. Open positions and orders stay with {broker.name}.
                  </p>
                )}
                <p>
                  This removes the saved {broker?.name} keys from OpenAlgo. To use {broker?.name}{' '}
                  again, enter its keys here again.
                </p>
              </div>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
            {/* Forgetting removes saved keys, so the action takes the loss colour. */}
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
              onClick={handleForget}
            >
              {broker?.active ? 'Sign out and forget' : 'Forget'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SignInFrame>
  )
}

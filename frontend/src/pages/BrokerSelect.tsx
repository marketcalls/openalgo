import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpen, Info, Search, Settings } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import {
  BrokerConfigError,
  type BrokerEntry,
  brokerConfigApi,
  brokerStatus,
  sortBrokers,
} from '@/api/broker-config'
import { BrokerAuthSignOut } from '@/components/auth/BrokerAuthSignOut'
import { BrokerSwitchConfirm } from '@/components/auth/BrokerSwitchConfirm'
import { HairlineGrid } from '@/components/public/HairlineGrid'
import { SignInFrame } from '@/components/sign-in/SignInFrame'
import { RULE } from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/page-loader'
import {
  BROKER_SETUP_PATH,
  brokerConfigPath,
  fetchLiveBroker,
  resumeBrokerSession,
  startBrokerLogin,
} from '@/lib/brokerProfiles'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useBrokerStore } from '@/stores/brokerStore'

/** A page band: full width, its own hairline under it. */
const BAND = cn('border-b border-line px-4 md:px-6', RULE)

/** Page controls: 44 on touch widths, 36 on tablets, 32 from 1280. */
const CONTROL = 'h-11 md:h-9 xl:h-8'

/** Every card action, full width in its card. */
const CARD_ACTION = cn(CONTROL, 'w-full')

/**
 * Select Broker, a card per broker, as OpenAlgo Desktop has it.
 *
 * Keys can be saved for many brokers; one broker is logged in at a time.
 * "Login with" asks the server to start the sign-in (the broker's own site,
 * the in-app form, or one action with the saved keys). Logging in to another
 * broker while one is live asks first; the server ends that session only
 * when the new sign-in completes.
 */

/** Brokers whose market data needs a paid data subscription. */
const DATA_SUBSCRIPTION_NOTE: Record<string, string> = {
  zerodha: 'Zerodha requires an active Kite Connect data subscription for market data access.',
  dhan: 'Dhan requires an active Data API subscription for market data access.',
}

/**
 * The sentence for a refused broker login, which comes back here as
 * /broker?error=<code>&broker=<id>. Only these fixed sentences are shown: the
 * query string is set by whoever built the link, so its text never reaches
 * the page.
 */
const LOGIN_ERRORS: Record<string, string> = {
  login_not_started:
    'This broker login was not started from OpenAlgo, or it took longer than 10 minutes. Start the broker login again.',
  form_expired: 'This login form has expired. Reload the page and try again.',
  broker_unavailable:
    'This broker could not be logged in to right now. Check its keys under Broker Configuration, then try again.',
  // A login that completed while the logged-in broker still ran Live
  // automation: that broker stays logged in.
  switch_refused:
    'The broker you are logged in to still runs Live strategies or protection, so it stayed logged in. Stop them first, then switch.',
  account_mismatch:
    'This login is for a different account than the client ID saved for this broker. Log in with that account, or change the client ID under Broker Configuration.',
  // The broker did not say which account the login is for, so it was not stored.
  account_unverified:
    'The broker did not confirm which account this login is for, so it was not stored. Log in again.',
  // A sign-out on any device, or a password change, while this broker login
  // was at the broker's site.
  signed_out:
    'Your OpenAlgo sign-in ended while this broker login was in progress. Sign in and log in to the broker again.',
}
const LOGIN_FAILED = 'The broker login did not complete. Try again.'

function loginErrorMessage(code: string): string {
  return Object.hasOwn(LOGIN_ERRORS, code) ? LOGIN_ERRORS[code] : LOGIN_FAILED
}

function StatusBadge({ broker }: { broker: BrokerEntry }) {
  const status = brokerStatus(broker)
  if (status === 'Active') return <Badge variant="profit">Active</Badge>
  if (status === 'Configured') return <Badge variant="secondary">Configured</Badge>
  return <Badge variant="outline">Not Configured</Badge>
}

export default function BrokerSelect() {
  const { user } = useAuthStore()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [filter, setFilter] = useState('')
  const [starting, setStarting] = useState<string | null>(null)
  // The reason a sign-in failed, shown on that broker's card.
  const [cardError, setCardError] = useState<{ broker: string; message: string } | null>(null)
  const [pageError, setPageError] = useState<string | null>(null)
  // A login waiting for the trader to confirm ending the live session.
  const [pendingLogin, setPendingLogin] = useState<{ from: string; to: string } | null>(null)
  // The broker whose Open Dashboard the server refused: its session ended or
  // could not be checked, so its card offers a new sign-in even while the
  // list still marks it active.
  const [reloginBroker, setReloginBroker] = useState<string | null>(null)

  const list = useQuery({
    queryKey: ['broker-list'],
    queryFn: brokerConfigApi.list,
    staleTime: 0,
    retry: false,
  })

  // A broker sign-in that failed comes back here with a code for the reason
  // (`/broker?error=...&broker=...`).
  useEffect(() => {
    const code = searchParams.get('error')
    if (!code) return
    const message = loginErrorMessage(code)
    const broker = searchParams.get('broker')
    if (broker) setCardError({ broker, message })
    else setPageError(message)
    // Shown once: a reload does not bring the old reason back.
    setSearchParams({}, { replace: true })
  }, [searchParams, setSearchParams])

  useEffect(() => {
    if (list.error instanceof BrokerConfigError && list.error.status === 401) {
      navigate('/login', { replace: true })
    }
  }, [list.error, navigate])

  const brokers = useMemo(() => sortBrokers(list.data?.brokers ?? []), [list.data])
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return brokers
    return brokers.filter((b) => b.name.toLowerCase().includes(q) || b.id.includes(q))
  }, [brokers, filter])
  const nameOf = (id: string) => brokers.find((b) => b.id === id)?.name ?? id

  // A card error for a broker that is not listed shows at the top instead.
  // Moved while rendering, so the reason is never missing from the page for a
  // frame; clearing the card error ends it.
  if (cardError && list.data && !list.data.brokers.some((b) => b.id === cardError.broker)) {
    setPageError(cardError.message)
    setCardError(null)
  }
  // Once the list no longer marks that broker active, its card offers the
  // sign-in on its own; a later session on it must open the dashboard again.
  if (
    reloginBroker &&
    list.data &&
    !list.data.brokers.some((b) => b.id === reloginBroker && b.active)
  ) {
    setReloginBroker(null)
  }

  // Ask the server to start the sign-in; it answers with where it begins.
  const startSignIn = async (broker: BrokerEntry) => {
    setStarting(broker.id)
    setCardError(null)
    setPageError(null)
    // This sign-in may replace the logged-in broker's session: an answer
    // about the old session's capabilities still in flight must never be
    // applied after it.
    useBrokerStore.getState().clearCapabilities()
    const started = await startBrokerLogin(broker.id, reloginBroker === broker.id)
    if (started.error !== undefined) {
      setCardError({ broker: broker.id, message: started.error })
      setStarting(null)
      // Refused: the server says which broker is logged in now, not what
      // this page assumed.
      await refresh()
      void useBrokerStore.getState().fetchCapabilities()
      return
    }
    setReloginBroker(null)
    window.location.href = started.url
  }

  // One broker at a time. Logging in to another is confirmed first; the
  // server ends the live session only when the new sign-in completes, so
  // one that fails or is abandoned leaves the logged-in broker connected.
  const handleLogin = async (broker: BrokerEntry) => {
    const live = await fetchLiveBroker(list.data?.logged_in ?? null)
    if (live && live !== broker.id) {
      // Live automation or unsettled orders on the logged-in broker refuse
      // the switch outright (the server enforces it too): say why instead
      // of offering the confirm.
      const refusal = list.data?.switch_refusal
      if (refusal) {
        setCardError({ broker: broker.id, message: refusal })
        await refresh()
        return
      }
      setPendingLogin({ from: live, to: broker.id })
      return
    }
    await startSignIn(broker)
  }

  const confirmLogin = async () => {
    const pending = pendingLogin
    setPendingLogin(null)
    const broker = brokers.find((b) => b.id === pending?.to)
    if (!pending || !broker) return
    await startSignIn(broker)
  }

  // On the web the live broker may have been logged in from another device:
  // this browser joins that session before opening the dashboard.
  const openDashboard = async (broker: BrokerEntry) => {
    setStarting(broker.id)
    setCardError(null)
    const refusal = await resumeBrokerSession()
    if (refusal) {
      setCardError({ broker: broker.id, message: refusal })
      setReloginBroker(broker.id)
      setStarting(null)
      await refresh()
      return
    }
    window.location.href = '/dashboard'
  }

  // Read the broker list again (which broker is logged in, which are saved).
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ['broker-list'] })
  }

  // One primary at a time: Open Dashboard when a broker is logged in; in the
  // morning, with none logged in, the first configured broker's Login with.
  const opensDashboard = (broker: BrokerEntry) => broker.active && reloginBroker !== broker.id
  const primaryLogin = shown.some(opensDashboard)
    ? null
    : (shown.find((b) => !opensDashboard(b) && b.configured)?.id ?? null)

  if (list.isLoading) {
    return (
      <SignInFrame ground="surface">
        <div className="flex flex-1 items-center justify-center">
          <Spinner size={32} aria-hidden={false} aria-label="Loading brokers" />
        </div>
      </SignInFrame>
    )
  }

  return (
    <SignInFrame ground="surface">
      <div
        className={cn(BAND, 'flex flex-col gap-4 py-5 md:flex-row md:items-end md:justify-between')}
      >
        <div className="flex min-w-0 flex-col gap-1">
          <h1 className="text-2xl leading-8 font-semibold tracking-[-0.02em] font-stretch-[112.5%] text-foreground">
            Select Broker
          </h1>
          <p className="text-sm leading-5 text-text-2">
            {user?.username ? (
              <>
                Welcome, <span className="font-medium text-foreground">{user.username}</span>.{' '}
              </>
            ) : null}
            Save keys for as many brokers as you like; one broker is logged in at a time.
          </p>
        </div>
        <div className="grid shrink-0 grid-cols-2 items-center gap-2 md:flex md:gap-3">
          <Button asChild variant="outline" className={cn(CONTROL, 'col-span-2')}>
            <Link to={BROKER_SETUP_PATH}>
              <Settings />
              Broker Configuration
            </Link>
          </Button>
          <Button asChild variant="ghost" className={cn(CONTROL, 'text-text-2')}>
            <a href="https://docs.openalgo.in" target="_blank" rel="noopener noreferrer">
              <BookOpen />
              Documentation
            </a>
          </Button>
          <BrokerAuthSignOut className={cn(CONTROL, 'justify-center')} />
        </div>
      </div>

      {(pageError || list.error) && (
        <div className={cn(BAND, 'py-3')}>
          <Alert variant="destructive">
            <AlertDescription>
              {pageError ??
                (list.error instanceof Error
                  ? list.error.message
                  : 'Could not load your brokers. Try again.')}
            </AlertDescription>
          </Alert>
        </div>
      )}

      <div className={cn(BAND, 'flex flex-col gap-3 py-3')}>
        <div className="relative w-full md:max-w-sm">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-text-3"
          />
          <Input
            aria-label="Search brokers"
            placeholder="Search brokers"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className={cn(CONTROL, 'pl-9')}
          />
        </div>

        {shown.length === 0 && !list.error && (
          <p className="text-sm leading-5 text-text-2">No broker matches "{filter}".</p>
        )}
      </div>

      <HairlineGrid className="grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {shown.map((broker) => {
          const error = cardError?.broker === broker.id ? cardError.message : null
          const note = DATA_SUBSCRIPTION_NOTE[broker.id]
          // A broker with no keys reads as one compact row on a phone: the
          // exchanges at the left and Configure beside them.
          const compact = !broker.configured && !broker.active && !error
          return (
            <div
              key={broker.id}
              data-testid={`broker-card-${broker.id}`}
              className={cn(
                'relative flex min-w-0 flex-col gap-3 border-r border-b border-line p-4',
                RULE,
                compact &&
                  'max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:items-end max-md:gap-x-4',
                // The logged-in broker is the current thing: a 2px accent rule at its left.
                broker.active &&
                  'before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-brand'
              )}
            >
              <div className="flex items-center justify-between gap-2 max-md:col-span-2">
                <div className="min-w-0 break-words text-base leading-6 font-semibold text-foreground">
                  {broker.name}
                </div>
                <StatusBadge broker={broker} />
              </div>
              <p className="font-mono text-xs leading-4 text-text-2">
                {broker.exchanges.length > 0
                  ? `Exchanges: ${broker.exchanges.join(', ')}`
                  : 'Exchanges: not listed'}
              </p>
              <div className="mt-auto flex flex-col gap-3">
                {note && (broker.configured || broker.active) && (
                  <p className="flex gap-2 text-xs leading-4 text-warning">
                    <Info aria-hidden="true" className="size-4 shrink-0" />
                    {note}
                  </p>
                )}
                {error && (
                  <Alert variant="destructive" role="alert">
                    <AlertDescription>{error}</AlertDescription>
                  </Alert>
                )}
                {opensDashboard(broker) ? (
                  <Button
                    className={CARD_ACTION}
                    onClick={() => openDashboard(broker)}
                    disabled={starting !== null}
                  >
                    {starting === broker.id ? (
                      <>
                        <Spinner />
                        Opening...
                      </>
                    ) : (
                      'Open Dashboard'
                    )}
                  </Button>
                ) : broker.configured ? (
                  <Button
                    variant={primaryLogin === broker.id ? 'default' : 'secondary'}
                    className={CARD_ACTION}
                    onClick={() => handleLogin(broker)}
                    disabled={starting !== null}
                  >
                    {starting === broker.id ? (
                      <>
                        <Spinner />
                        Connecting...
                      </>
                    ) : (
                      `Login with ${broker.name}`
                    )}
                  </Button>
                ) : (
                  <Button
                    asChild
                    variant="outline"
                    className={cn(CARD_ACTION, compact && 'max-md:w-auto max-md:px-4')}
                  >
                    <Link to={brokerConfigPath(broker.id)}>Configure</Link>
                  </Button>
                )}
                {broker.configured && (
                  <div className="text-center text-xs leading-4">
                    <Link
                      to={brokerConfigPath(broker.id)}
                      className="inline-flex h-11 items-center rounded-sm text-text-2 underline md:h-6 underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                      aria-label={`Edit ${broker.name} keys`}
                    >
                      Edit keys
                    </Link>
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </HairlineGrid>

      <BrokerSwitchConfirm
        from={pendingLogin ? nameOf(pendingLogin.from) : null}
        to={pendingLogin ? nameOf(pendingLogin.to) : ''}
        onCancel={() => setPendingLogin(null)}
        onConfirm={confirmLogin}
      />
    </SignInFrame>
  )
}

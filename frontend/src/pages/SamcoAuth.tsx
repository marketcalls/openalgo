import {
  ArrowLeft,
  Check,
  CircleAlert,
  ExternalLink,
  Network,
  Shield,
  TriangleAlert,
  X,
} from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { syncBrokerSession } from '@/components/auth/AuthSync'
import { MarkTile, PlateTitle, SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import { ACTION, LEAD } from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { KeyValueList } from '@/components/ui/key-value-list'
import { Spinner } from '@/components/ui/page-loader'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

const DASHBOARD_URL = 'https://tradeapi.samco.in/app/login'

interface IpStatus {
  src_ip: string
  primary_ip: string
  secondary_ip: string
  matches: boolean
  matched_as: string | null
  message: string
  dashboard_url: string
}

export default function SamcoAuth() {
  const navigate = useNavigate()
  const { login } = useAuthStore()

  const [isConnecting, setIsConnecting] = useState(false)
  const [isCheckingIp, setIsCheckingIp] = useState(false)
  const [connected, setConnected] = useState(false)
  const [ipStatus, setIpStatus] = useState<IpStatus | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Exchange the API key/secret configured in .env for a daily session token.
  async function handleConnect() {
    setIsConnecting(true)
    setError(null)

    try {
      const csrfToken = await fetchCSRFToken()
      const form = new FormData()
      form.append('csrf_token', csrfToken)

      const response = await fetch('/samco/callback', {
        method: 'POST',
        body: form,
        credentials: 'include',
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        login('', 'samco')
        // No page reload follows, so load the API key, capabilities and app
        // mode now; without the key every order ticket stays disabled.
        await syncBrokerSession()
        setConnected(true)
        showToast.success('Connected to Samco')
        await checkIpStatus()
      } else {
        setError(data.message || 'Authentication failed. Please try again.')
      }
    } catch {
      setError('Authentication failed. Please check your API credentials and try again.')
    } finally {
      setIsConnecting(false)
    }
  }

  // GET /ip/whoami - confirms the IP Samco sees matches a registered static IP.
  async function checkIpStatus() {
    setIsCheckingIp(true)
    // Clear the previous failure so a successful recheck (e.g. after
    // registering the IP) does not leave the old banner on screen.
    setError(null)

    try {
      const response = await fetch('/samco/ip-status', { credentials: 'include' })
      const data = await readJsonReply(response)

      if (data.status === 'success') {
        setIpStatus(data)
      } else {
        setError(data.message || 'Could not verify the static IP status.')
      }
    } catch {
      setError('Could not verify the static IP status.')
    } finally {
      setIsCheckingIp(false)
    }
  }

  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-3 lg:gap-4">
            {/* The tile sits before the title on a phone and above it from 1024. */}
            <div className="flex items-center gap-3 lg:flex-col lg:items-start lg:gap-6">
              <MarkTile icon={Shield} />
              <PlateTitle as="div">Connect to Samco</PlateTitle>
            </div>
            <p className={LEAD}>
              Samco Trade API v3.2 authenticates with an API Key and API Secret from an OAuth app.
              Create the app, copy both values into your <code className="font-mono">.env</code> as{' '}
              <code className="font-mono">BROKER_API_KEY</code> and{' '}
              <code className="font-mono">BROKER_API_SECRET</code>, and register this server's IP
              under Static IPs.
            </p>
          </div>
        }
        panel={
          <div className="flex flex-col gap-4">
            <Button asChild variant="outline" className={cn(ACTION, 'w-full')}>
              <a href={DASHBOARD_URL} target="_blank" rel="noopener noreferrer">
                Open Samco Web Dashboard
                <ExternalLink />
              </a>
            </Button>

            {error && (
              <Alert variant="destructive">
                <CircleAlert />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            {!connected && (
              <Button
                className={cn(ACTION, 'w-full')}
                onClick={handleConnect}
                disabled={isConnecting}
              >
                {isConnecting ? (
                  <>
                    <Spinner />
                    Connecting
                  </>
                ) : (
                  'Connect'
                )}
              </Button>
            )}

            {connected && (
              <Alert>
                <Check />
                <AlertDescription>
                  Session token generated. It stays valid until 08:00 IST tomorrow.
                </AlertDescription>
              </Alert>
            )}

            {isCheckingIp && (
              <div className="flex items-center gap-2 text-sm leading-5 text-text-2">
                <Spinner />
                Verifying static IP
              </div>
            )}

            {ipStatus && (
              <div className="flex flex-col gap-3 rounded-md border border-line p-4">
                <div className="flex items-center gap-2 text-sm leading-5 font-medium text-foreground">
                  <Network aria-hidden="true" className="size-4 text-text-2" />
                  Static IP
                  {ipStatus.matches ? (
                    <span className="ml-auto flex items-center gap-1 text-profit">
                      <Check aria-hidden="true" className="size-4" />
                      {ipStatus.matched_as}
                    </span>
                  ) : (
                    <span className="ml-auto flex items-center gap-1 text-loss">
                      <X aria-hidden="true" className="size-4" />
                      Not registered
                    </span>
                  )}
                </div>

                {/* Wrapped, never cut: these are the addresses the trader registers with Samco. */}
                <KeyValueList
                  wrap
                  items={[
                    { label: 'This server', value: ipStatus.src_ip || 'unknown' },
                    { label: 'Primary', value: ipStatus.primary_ip || 'not set' },
                    { label: 'Secondary', value: ipStatus.secondary_ip || 'not set' },
                  ]}
                />

                {!ipStatus.matches && (
                  <Alert variant="destructive">
                    <TriangleAlert />
                    <AlertDescription>
                      Order APIs will reject this host. Register {ipStatus.src_ip || 'this IP'}{' '}
                      under Static IPs in the dashboard. SEBI allows one IP change every 7 days.
                    </AlertDescription>
                  </Alert>
                )}
              </div>
            )}

            {connected && (
              <div className="flex gap-2">
                <Button variant="outline" className={cn(ACTION, 'flex-1')} onClick={checkIpStatus}>
                  Recheck IP
                </Button>
                <Button className={cn(ACTION, 'flex-1')} onClick={() => navigate('/dashboard')}>
                  Continue
                </Button>
              </div>
            )}

            <Button asChild variant="ghost" className={cn(ACTION, 'w-full text-text-2')}>
              <Link to="/broker">
                <ArrowLeft />
                Back to brokers
              </Link>
            </Button>
          </div>
        }
      />
    </SignInFrame>
  )
}

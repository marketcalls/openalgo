import { ArrowRight, Check, Copy, Eye, EyeOff, Info, Key, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { type DeviceRow, devicesApi, TRADING_SCOPE } from '@/api/devices'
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
import { Button, buttonVariants } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { quotedName } from '@/lib/deviceText'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// One panel of the tiling: a hairline under it and none around it.
const PANEL = 'border-0 border-b'
const MICRO_LABEL =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]'
// 36 on desktop and tablet, 44 on a phone.
const CONTROL = 'h-11 px-[15px] md:h-9'
const COLUMNS =
  'grid flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_360px] xl:grid-cols-[minmax(0,1fr)_400px]'
// From 1024 the Playground column runs the full body height, so its rule meets
// the status strip and it needs no rule of its own below.
const PLAYGROUND = cn(PANEL, 'lg:border-b-0 lg:border-l')

/**
 * The page fills the body between the top bar and the status strip from 1024:
 * the 48 top bar and the 28 strip in the side rail frame; the 48 bar with its
 * 1 rule, the 40 title row and the strip under the classic top bar.
 */
function bodyHeight(nav: string): string {
  return cn(
    'flex flex-col',
    nav === 'top' ? 'lg:min-h-[calc(100dvh-117px)]' : 'lg:min-h-[calc(100dvh-76px)]'
  )
}

export default function ApiKey() {
  const nav = useThemeStore((s) => s.nav)
  const [apiKey, setApiKey] = useState<string | null>(null)
  const [hasApiKey, setHasApiKey] = useState(false)
  const [showApiKey, setShowApiKey] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [isRegenerating, setIsRegenerating] = useState(false)
  const [showRegenerateDialog, setShowRegenerateDialog] = useState(false)
  // Devices signed in with a code keep working after a regenerate (they use
  // the account's key on the server), so the confirmation names the ones that
  // can trade and offers to sign every device out in the same step (M-6).
  const [signedInDevices, setSignedInDevices] = useState<DeviceRow[]>([])
  const [alsoSignOutDevices, setAlsoSignOutDevices] = useState(false)

  // Order mode state
  const [orderMode, setOrderMode] = useState<'auto' | 'semi_auto'>('auto')
  const [isTogglingMode, setIsTogglingMode] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time API key load on mount; fetchApiKeyData has no reactive inputs // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no inputs, so no reply can be superseded, and a reply after unmount only sets state React ignores
  useEffect(() => {
    fetchApiKeyData()
  }, [])

  const fetchApiKeyData = async () => {
    setIsLoading(true)
    try {
      const response = await fetch('/apikey', {
        credentials: 'include',
        headers: {
          Accept: 'application/json',
        },
      })

      if (response.ok) {
        const contentType = response.headers.get('content-type')
        if (contentType?.includes('application/json')) {
          const data = await response.json()
          setApiKey(data.api_key || null)
          setHasApiKey(!!data.api_key)
          setOrderMode(data.order_mode || 'auto')
        } else {
          // Backend returned HTML - this shouldn't happen now
          showToast.error('Failed to load API key - please refresh', 'system')
        }
      }
    } catch (_error) {
      showToast.error('Failed to load API key', 'system')
    } finally {
      setIsLoading(false)
    }
  }

  const handleCopyApiKey = async () => {
    if (apiKey) {
      try {
        await navigator.clipboard.writeText(apiKey)
        showToast.success('API key copied to clipboard', 'clipboard')
      } catch {
        showToast.error('Failed to copy API key', 'clipboard')
      }
    }
  }

  const openRegenerateDialog = async () => {
    setAlsoSignOutDevices(false)
    setSignedInDevices([])
    setShowRegenerateDialog(true)
    try {
      setSignedInDevices((await devicesApi.list()).active)
    } catch {
      // Device sign-in is off or unreachable: nothing to offer.
      setSignedInDevices([])
    }
  }

  const signOutAllDevices = async () => {
    try {
      const outcome = await devicesApi.signOutAll(false)
      const devices = `${outcome.signed_out} ${outcome.signed_out === 1 ? 'device' : 'devices'}`
      showToast.success(`Signed out ${devices}.`, 'system')
    } catch (error) {
      showToast.error(
        error instanceof Error
          ? `The devices are still signed in. ${error.message}`
          : 'The devices are still signed in. Sign them out on Connected devices.',
        'system'
      )
    }
  }

  const handleRegenerateApiKey = async () => {
    const signOutDevices = alsoSignOutDevices && signedInDevices.length > 0
    setIsRegenerating(true)
    setShowRegenerateDialog(false)

    try {
      const csrfToken = await fetchCSRFToken()

      const response = await fetch('/apikey', {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify({}),
      })

      // A refused request is marked status 'error', so it can never be taken
      // for a new key even if its body carried one.
      const data = await readJsonReply(response)

      if (data.status !== 'error' && data.api_key) {
        setApiKey(data.api_key)
        setHasApiKey(true)
        setShowApiKey(true)
        showToast.success('API key generated successfully', 'system')
        if (signOutDevices) await signOutAllDevices()
      } else {
        showToast.error(data.error || 'Failed to generate API key', 'system')
      }
    } catch (_error) {
      showToast.error('Failed to generate API key', 'system')
    } finally {
      setIsRegenerating(false)
    }
  }

  const handleToggleOrderMode = async () => {
    const newMode = orderMode === 'auto' ? 'semi_auto' : 'auto'
    setIsTogglingMode(true)

    try {
      const csrfToken = await fetchCSRFToken()

      const response = await fetch('/apikey/mode', {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify({ mode: newMode }),
      })

      const data = await readJsonReply(response)

      if (data.status !== 'error' && data.mode) {
        setOrderMode(data.mode)
        showToast.success(
          `Order mode updated to ${data.mode === 'semi_auto' ? 'Semi-Auto' : 'Auto'}`,
          'system'
        )
      } else {
        showToast.error(data.error || 'Failed to update order mode', 'system')
      }
    } catch (_error) {
      showToast.error('Failed to update order mode', 'system')
    } finally {
      setIsTogglingMode(false)
    }
  }

  if (isLoading) {
    return (
      <div data-page-flush className={bodyHeight(nav)}>
        <div className={COLUMNS}>
          <div className="flex flex-col">
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>API Key Management</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <Skeleton className="h-4 w-3/4" />
                <Skeleton className="h-11 w-full" />
                <Skeleton className="h-9 w-44" />
              </CardContent>
            </Card>
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Order Execution Mode</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <Skeleton className="h-4 w-1/2" />
                <Skeleton className="h-9 w-full md:max-w-[480px]" />
                <Skeleton className="h-11 w-full" />
              </CardContent>
            </Card>
          </div>
          <Card className={PLAYGROUND}>
            <CardHeader>
              <CardTitle>API Playground</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-9 w-36" />
            </CardContent>
          </Card>
        </div>
      </div>
    )
  }

  return (
    <div data-page-flush className={bodyHeight(nav)}>
      <div className={COLUMNS}>
        <div className="flex flex-col">
          {/* API Key Management */}
          <Card className={PANEL}>
            <CardHeader>
              <CardTitle>API Key Management</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="text-text-2 max-w-[640px] text-sm leading-5">
                {hasApiKey
                  ? 'Your API key was automatically generated during account creation. You can view it below or generate a new one if needed.'
                  : 'Your API key could not be found. Please generate a new one.'}
              </p>

              {/* The key wraps rather than truncates, so the last eight characters the mask
                  keeps are never cut off on a narrow screen. */}
              <div className="bg-raised flex min-h-11 items-start gap-2 rounded-md py-1 pr-1 pl-3 md:items-center">
                <Key className="text-text-3 mt-2.5 size-4 shrink-0 md:mt-0" aria-hidden="true" />
                <code
                  className={cn(
                    'flex-1 py-1.5 font-mono text-xs leading-5 break-all xl:text-sm',
                    hasApiKey ? 'text-foreground' : 'text-text-3'
                  )}
                >
                  {hasApiKey
                    ? showApiKey
                      ? apiKey
                      : `${apiKey?.slice(0, 8)}${'•'.repeat(32)}${apiKey?.slice(-8)}`
                    : 'No API key generated'}
                </code>
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-11 shrink-0 md:size-9"
                  onClick={() => setShowApiKey(!showApiKey)}
                  disabled={!hasApiKey}
                  title={showApiKey ? 'Hide API key' : 'Show API key'}
                  aria-label={showApiKey ? 'Hide API key' : 'Show API key'}
                >
                  {showApiKey ? <EyeOff /> : <Eye />}
                </Button>
              </div>

              <div className="grid grid-cols-2 gap-2 md:flex md:flex-wrap">
                <Button onClick={handleCopyApiKey} disabled={!hasApiKey} className={CONTROL}>
                  <Copy />
                  Copy
                </Button>

                <Button
                  variant="outline"
                  className={CONTROL}
                  onClick={openRegenerateDialog}
                  disabled={isRegenerating}
                >
                  <RefreshCw className={isRegenerating ? 'animate-spin' : undefined} />
                  {hasApiKey ? 'Regenerate' : 'Generate'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* Order Execution Mode */}
          <Card className={PANEL}>
            <CardHeader>
              <CardTitle>
                <h3>Order Execution Mode</h3>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="text-text-2 text-sm leading-5">
                Choose between automatic execution or manual approval.
              </p>

              {/* Two buttons on one track, drawn as a segmented control. No green or
                  yellow fill: the current mode is the lifted segment. */}
              <div className="md:max-w-[480px]">
                <div className="bg-raised grid grid-cols-2 gap-0.5 rounded-md p-0.5">
                  <Button
                    variant="ghost"
                    className={cn(
                      'h-10 rounded-sm md:h-8',
                      orderMode === 'auto' &&
                        'border-line bg-surface text-foreground hover:bg-surface'
                    )}
                    onClick={() => orderMode !== 'auto' && handleToggleOrderMode()}
                    disabled={isTogglingMode}
                  >
                    Auto Mode
                  </Button>

                  <Button
                    variant="ghost"
                    className={cn(
                      'h-10 rounded-sm md:h-8',
                      orderMode === 'semi_auto' &&
                        'border-line bg-surface text-foreground hover:bg-surface'
                    )}
                    onClick={() => orderMode !== 'semi_auto' && handleToggleOrderMode()}
                    disabled={isTogglingMode}
                  >
                    Semi-Auto
                  </Button>
                </div>
                <div className="text-text-3 mt-1.5 grid grid-cols-2 text-center text-xs leading-4">
                  <span>Execute immediately</span>
                  <span>Queue for approval</span>
                </div>
              </div>

              {/* Semi-Auto holds orders for someone to approve, which needs attention;
                  Auto is the quiet default. */}
              <Alert variant={orderMode === 'semi_auto' ? 'warning' : 'default'}>
                <Info className="h-4 w-4" />
                <AlertDescription>
                  Current mode:{' '}
                  <strong className="font-semibold">
                    {orderMode === 'semi_auto' ? 'Semi-Auto' : 'Auto'}
                  </strong>
                  {orderMode === 'semi_auto' ? (
                    <span>
                      {' '}
                      - All orders will be queued in{' '}
                      <Link
                        to="/action-center"
                        className="font-semibold underline decoration-current/45 underline-offset-4 hover:decoration-current"
                      >
                        Action Center
                      </Link>{' '}
                      for approval
                    </span>
                  ) : (
                    <span> - All orders will execute immediately</span>
                  )}
                </AlertDescription>
              </Alert>
            </CardContent>
          </Card>
        </div>

        {/* API Playground: a link to another page, so a quieter column. */}
        <Card className={PLAYGROUND}>
          <CardHeader>
            <CardTitle>API Playground</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <p className="text-text-2 text-sm leading-5">
              Test and explore OpenAlgo REST APIs directly in your browser. Send requests, view
              responses, and experiment with all available endpoints without writing any code.
            </p>

            <div className="space-y-2">
              <h3 className={MICRO_LABEL}>Features</h3>
              <ul className="text-foreground space-y-1.5 text-sm leading-5">
                <li className="flex items-start gap-2">
                  <Check className="text-text-2 mt-0.5 h-4 w-4 shrink-0" />
                  Send GET/POST requests to any endpoint
                </li>
                <li className="flex items-start gap-2">
                  <Check className="text-text-2 mt-0.5 h-4 w-4 shrink-0" />
                  Syntax highlighted JSON responses
                </li>
                <li className="flex items-start gap-2">
                  <Check className="text-text-2 mt-0.5 h-4 w-4 shrink-0" />
                  Copy response or cURL command
                </li>
              </ul>
            </div>

            <div className="space-y-2">
              <h3 className={MICRO_LABEL}>How it Works</h3>
              <ol className="text-foreground marker:text-text-3 list-inside list-decimal space-y-1.5 text-sm leading-5 marker:font-mono">
                <li>Select an endpoint from the sidebar</li>
                <li>Modify the request body as needed</li>
                <li>Click Send to execute the request</li>
                <li>View the JSON response instantly</li>
              </ol>
            </div>

            <div className="bg-raised rounded-md p-3">
              <p className="text-text-2 text-xs leading-4">
                <strong className="text-foreground font-medium">Tip:</strong> Your API key is
                automatically injected into requests when you use the Playground. No need to copy it
                manually.
              </p>
            </div>

            <Button asChild variant="outline" className={cn(CONTROL, 'w-full md:w-auto')}>
              <Link to="/playground">
                <ArrowRight />
                Open Playground
              </Link>
            </Button>
          </CardContent>
        </Card>
      </div>

      {/* Regenerate Confirmation Dialog */}
      <AlertDialog open={showRegenerateDialog} onOpenChange={setShowRegenerateDialog}>
        <AlertDialogContent role="alertdialog">
          <AlertDialogHeader>
            <AlertDialogTitle>
              {hasApiKey ? 'Regenerate API Key?' : 'Generate API Key?'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {hasApiKey
                ? 'Are you sure you want to regenerate your API key? The current key will be invalidated and any applications using it will need to be updated.'
                : 'Generate a new API key for authenticating your API requests?'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {signedInDevices.length > 0 && (
            <div className="bg-raised space-y-3 rounded-md p-3 text-sm leading-5">
              <p>Devices signed in with a code keep working: they use the new key on the server.</p>
              {signedInDevices.some((d) => d.scopes.includes(TRADING_SCOPE)) && (
                <div className="space-y-1">
                  <p className="font-medium">These devices can place orders:</p>
                  <ul className="text-text-2 list-disc pl-5">
                    {signedInDevices
                      .filter((d) => d.scopes.includes(TRADING_SCOPE))
                      .map((d) => (
                        <li key={d.device_id}>
                          {`${quotedName(d.device_name)} (${d.client_name})`}
                        </li>
                      ))}
                  </ul>
                </div>
              )}
              <div className="flex min-h-11 items-center gap-2 md:min-h-0">
                <Checkbox
                  id="also-sign-out-devices"
                  checked={alsoSignOutDevices}
                  onCheckedChange={(value) => setAlsoSignOutDevices(value === true)}
                />
                <Label htmlFor="also-sign-out-devices">Also sign out all devices</Label>
              </div>
            </div>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel className="h-11 md:h-8">Cancel</AlertDialogCancel>
            {/* The old key stops working at once, so the confirm is the loss fill; a first
                key replaces nothing and stays the plain primary. */}
            <AlertDialogAction
              className={cn(
                buttonVariants({ variant: hasApiKey ? 'destructive' : 'default' }),
                'h-11 md:h-8'
              )}
              onClick={handleRegenerateApiKey}
            >
              {hasApiKey ? 'Regenerate' : 'Generate'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

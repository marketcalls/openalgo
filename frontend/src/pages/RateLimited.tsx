import { Clock, House, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import { ACTION, LEAD, RULE, STATUS_CODE, STATUS_TITLE } from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { KeyValueList } from '@/components/ui/key-value-list'
import { cn } from '@/lib/utils'

export default function RateLimited() {
  const [countdown, setCountdown] = useState(60)
  const [canRetry, setCanRetry] = useState(false)

  useEffect(() => {
    if (countdown > 0) {
      const timer = setTimeout(() => setCountdown(countdown - 1), 1000)
      return () => clearTimeout(timer)
    } else {
      setCanRetry(true)
    }
  }, [countdown])

  const handleRetry = () => {
    // Go back to previous page or dashboard
    const referrer = document.referrer
    if (referrer?.includes(window.location.origin)) {
      window.location.href = referrer
    } else {
      window.location.href = '/dashboard'
    }
  }

  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-3 lg:gap-4">
            {/* One heading, read as before ("429 - Too Many Requests"), drawn as code over title. */}
            <h1 className="flex flex-col gap-2 text-foreground">
              <span className={cn(STATUS_CODE, 'text-warning')}>429</span>
              <span className="sr-only"> - </span>
              <span className={STATUS_TITLE}>Too Many Requests</span>
            </h1>
            <p className={LEAD}>
              You've made too many requests in a short period. Please take a moment and try again.
            </p>
          </div>
        }
        panel={
          <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-4">
              <Alert variant="warning">
                <Clock />
                <AlertTitle>Rate Limit Exceeded</AlertTitle>
                <AlertDescription>
                  To ensure fair usage and protect the system, request limits are enforced.
                </AlertDescription>
              </Alert>
              <div className="flex flex-col gap-1">
                <strong className="text-sm leading-5 font-medium text-foreground">
                  Common limits:
                </strong>
                <KeyValueList
                  items={[
                    { label: 'Login', value: '5 attempts per minute', mono: false },
                    { label: 'Orders', value: '10 per second', mono: false },
                    { label: 'API calls', value: '50 per second', mono: false },
                  ]}
                />
              </div>
            </div>

            <div className={cn('border-t border-line pt-5', RULE)}>
              {!canRetry ? (
                <div className="flex items-baseline gap-3">
                  <div className="font-mono text-[1.875rem] leading-9 font-semibold text-warning tabular-nums">
                    {countdown}s
                  </div>
                  <p className="text-sm leading-5 text-text-2">Wait before retrying</p>
                </div>
              ) : (
                <p className="text-sm leading-9 font-medium text-profit">You can retry now!</p>
              )}
            </div>

            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              <Button
                variant={canRetry ? 'default' : 'outline'}
                className={ACTION}
                onClick={handleRetry}
                disabled={!canRetry}
              >
                <RefreshCw className={cn(!canRetry && 'animate-spin motion-reduce:animate-none')} />
                {canRetry ? 'Retry Now' : 'Please Wait...'}
              </Button>

              <Button variant="outline" className={ACTION} asChild>
                <Link to="/">
                  <House />
                  Back to Home
                </Link>
              </Button>
            </div>

            <div className="text-sm leading-5 text-text-2">
              <p className="mb-1">
                <strong className="font-medium text-foreground">Tips to avoid rate limits:</strong>
              </p>
              <ul className="list-inside list-disc marker:text-text-3">
                <li>Space out your API requests</li>
                <li>Use batch endpoints when available</li>
                <li>Cache responses locally when possible</li>
              </ul>
            </div>
          </div>
        }
      />
    </SignInFrame>
  )
}

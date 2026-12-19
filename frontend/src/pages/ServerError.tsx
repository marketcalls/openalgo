import { House, LogOut, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { QuickLinks } from '@/components/sign-in/QuickLinks'
import { SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import { ACTION, LEAD, STATUS_CODE, STATUS_TITLE } from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

export default function ServerError() {
  const [isLoggingOut, setIsLoggingOut] = useState(false)

  const handleLogout = async () => {
    setIsLoggingOut(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/auth/logout', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
      })

      if (response.ok) {
        window.location.href = '/login'
      } else {
        showToast.error('Failed to logout. Please try again.')
      }
    } catch {
      // If logout fails, redirect to login anyway
      window.location.href = '/login'
    } finally {
      setIsLoggingOut(false)
    }
  }

  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-3 lg:gap-4">
            {/* One heading, read as before ("500 - Internal Server Error"), drawn as code over title. */}
            <h1 className="flex flex-col gap-2 text-foreground">
              <span className={cn(STATUS_CODE, 'text-loss')}>500</span>
              <span className="sr-only"> - </span>
              <span className={STATUS_TITLE}>Internal Server Error</span>
            </h1>
            <p className={LEAD}>
              Oops! Something went wrong. Don't worry, we're here to help you resolve this.
            </p>
          </div>
        }
        panel={
          <div className="flex flex-col gap-6">
            <Alert variant="warning">
              <TriangleAlert />
              <AlertTitle>Common Cause</AlertTitle>
              <AlertDescription>
                Please check if your <strong className="font-medium">API Key</strong> or{' '}
                <strong className="font-medium">API Secret</strong> is valid. If you updated the{' '}
                <strong className="font-medium">.env</strong> file while logged in, logout and login
                again to refresh credentials.
              </AlertDescription>
            </Alert>

            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              <Button
                variant="danger-outline"
                className={ACTION}
                onClick={handleLogout}
                disabled={isLoggingOut}
              >
                <LogOut />
                {isLoggingOut ? 'Logging out...' : 'Logout & Fix Issue'}
              </Button>

              <Button variant="outline" className={ACTION} asChild>
                <Link to="/">
                  <House />
                  Back to Home
                </Link>
              </Button>
            </div>

            <QuickLinks />
          </div>
        }
      />
    </SignInFrame>
  )
}

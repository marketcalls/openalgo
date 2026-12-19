import { House, LogIn } from 'lucide-react'
import { Link } from 'react-router'
import { QuickLinks } from '@/components/sign-in/QuickLinks'
import { SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import { ACTION, LEAD, STATUS_CODE, STATUS_TITLE } from '@/components/sign-in/signInStyles'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

export default function NotFound() {
  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-3 lg:gap-4">
            {/* One heading, read as before ("404 - Page Not Found"), drawn as code over title. */}
            <h1 className="flex flex-col gap-2 text-foreground">
              <span className={cn(STATUS_CODE, 'text-foreground')}>404</span>
              <span className="sr-only"> - </span>
              <span className={STATUS_TITLE}>Page Not Found</span>
            </h1>
            <p className={LEAD}>
              The page you're looking for doesn't exist or has been moved. Don't worry, let's get
              you back on track.
            </p>
          </div>
        }
        panel={
          <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              <Button className={ACTION} asChild>
                <Link to="/">
                  <House />
                  Back to Home
                </Link>
              </Button>

              <Button variant="outline" className={ACTION} asChild>
                <Link to="/login">
                  <LogIn />
                  Login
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

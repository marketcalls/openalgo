import { Check, CircleAlert, Info } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { PasswordRules } from '@/components/sign-in/PasswordRules'
import { CentredSignInFrame, PlateTitle } from '@/components/sign-in/SignInFrame'
import {
  ACTION,
  CAPTION,
  FIELD,
  FIELD_STACK,
  FORM_STACK,
  LEAD,
  RULE,
} from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { Progress } from '@/components/ui/progress'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface PasswordRequirements {
  length: boolean
  uppercase: boolean
  lowercase: boolean
  number: boolean
  special: boolean
}

function calculatePasswordStrength(password: string): number {
  let score = 0
  if (password.length >= 8) score += 20
  if (password.length >= 12) score += 10
  if (password.length >= 16) score += 10
  if (/[A-Z]/.test(password)) score += 15
  if (/[a-z]/.test(password)) score += 15
  if (/[0-9]/.test(password)) score += 15
  if (/[!@#$%^&*]/.test(password)) score += 15
  return score
}

function checkPasswordRequirements(password: string): PasswordRequirements {
  return {
    length: password.length >= 8,
    uppercase: /[A-Z]/.test(password),
    lowercase: /[a-z]/.test(password),
    number: /[0-9]/.test(password),
    special: /[!@#$%^&*]/.test(password),
  }
}

export default function Setup() {
  const navigate = useNavigate()
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [formData, setFormData] = useState({
    username: '',
    email: '',
    password: '',
    confirmPassword: '',
  })
  const [requirements, setRequirements] = useState<PasswordRequirements>({
    length: false,
    uppercase: false,
    lowercase: false,
    number: false,
    special: false,
  })
  const [passwordStrength, setPasswordStrength] = useState(0)

  useEffect(() => {
    const reqs = checkPasswordRequirements(formData.password)
    setRequirements(reqs)
    setPasswordStrength(calculatePasswordStrength(formData.password))
  }, [formData.password])

  const allRequirementsMet = Object.values(requirements).every(Boolean)
  const passwordsMatch = formData.password === formData.confirmPassword
  const allFieldsFilled = Object.values(formData).every((v) => v.trim() !== '')
  const canSubmit = allRequirementsMet && passwordsMatch && allFieldsFilled

  const getStrengthLabel = () => {
    if (passwordStrength >= 80) return { label: 'Strong', color: 'text-profit' }
    if (passwordStrength >= 50) return { label: 'Medium', color: 'text-warning' }
    if (passwordStrength > 0) return { label: 'Weak', color: 'text-loss' }
    return { label: '', color: '' }
  }

  const strengthInfo = getStrengthLabel()

  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const { name, value } = e.target
    setFormData((prev) => ({ ...prev, [name]: value }))
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return

    setIsLoading(true)
    setError(null)

    try {
      // First, fetch CSRF token
      const setupCsrfToken = await fetchCSRFToken()

      const form = new FormData()
      form.append('username', formData.username)
      form.append('email', formData.email)
      form.append('password', formData.password)
      form.append('confirm_password', formData.confirmPassword)
      form.append('csrf_token', setupCsrfToken)

      const response = await fetch('/setup', {
        method: 'POST',
        body: form,
        credentials: 'include',
      })

      // Consume response body
      await response.text()

      // If setup was successful (response ok or redirected), go to login
      if (response.ok || response.redirected) {
        showToast.success('Account created successfully')
        // Clear any existing session by calling logout. /auth/logout is CSRF
        // protected, so the token has to be attached explicitly here - this is
        // a raw fetch, not the axios client that adds it via an interceptor.
        try {
          const csrfToken = await fetchCSRFToken()
          await fetch('/auth/logout', {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken },
            credentials: 'include',
          })
        } catch {
          // Ignore logout errors
        }
        navigate('/login')
      } else {
        setError('Setup failed. Please try again.')
      }
    } catch (_err) {
      setError('Setup failed. Please check your connection and try again.')
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <CentredSignInFrame>
      {/* As main laid it out: the heading and the note lead on a phone, and from
          1024 they sit at the left of the form. */}
      <div className="grid w-full max-w-6xl grid-cols-1 items-center gap-8 lg:grid-cols-2 lg:gap-16">
        <div className="flex flex-col gap-6 lg:pr-8">
          <div className="flex flex-col gap-3 lg:gap-4">
            <PlateTitle className="text-text-2">
              Initial <span className="text-foreground">Setup</span>
            </PlateTitle>
            <p className={LEAD}>
              Welcome to OpenAlgo! Create your administrator account to get started with algorithmic
              trading. This account will have full access to manage the platform.
            </p>
          </div>
          <Alert>
            <Info />
            <AlertDescription className="text-text-2">
              <strong className="mb-0.5 block font-medium text-foreground">First Time Setup</strong>
              This form will create the initial administrator account. After signing in, open your
              Profile and scan the TOTP QR code there to enable two-factor authentication and
              TOTP-based password resets.
            </AlertDescription>
          </Alert>
        </div>

        <section
          aria-label="Administrator account"
          className={cn('w-full border border-line bg-surface px-4 py-6 md:px-8 md:py-8', RULE)}
        >
          <form onSubmit={handleSubmit} className={FORM_STACK}>
            <div className={FIELD_STACK}>
              <Label htmlFor="username">Username</Label>
              <Input
                id="username"
                name="username"
                type="text"
                placeholder="Choose a username"
                value={formData.username}
                onChange={handleInputChange}
                required
                disabled={isLoading}
                autoComplete="username"
                className={FIELD}
              />
            </div>

            <div className={FIELD_STACK}>
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                name="email"
                type="email"
                placeholder="Enter your email"
                value={formData.email}
                onChange={handleInputChange}
                required
                disabled={isLoading}
                className={FIELD}
              />
            </div>

            <div className={FIELD_STACK}>
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                name="password"
                type="password"
                placeholder="Choose a password"
                value={formData.password}
                onChange={handleInputChange}
                required
                disabled={isLoading}
                autoComplete="new-password"
                className={FIELD}
              />
              {/* The meter fills in the threshold colours; the label repeats its band in words. */}
              <Progress value={passwordStrength} />
              {strengthInfo.label && (
                <p className={cn(CAPTION, 'font-medium', strengthInfo.color)}>
                  {strengthInfo.label}
                </p>
              )}
            </div>

            <div className={FIELD_STACK}>
              <Label htmlFor="confirmPassword">Confirm Password</Label>
              <Input
                id="confirmPassword"
                name="confirmPassword"
                type="password"
                placeholder="Confirm your password"
                value={formData.confirmPassword}
                onChange={handleInputChange}
                required
                disabled={isLoading}
                autoComplete="new-password"
                className={FIELD}
              />
              {formData.confirmPassword && (
                <p className={cn(CAPTION, passwordsMatch ? 'text-profit' : 'text-loss')}>
                  {passwordsMatch ? 'Passwords match' : 'Passwords do not match'}
                </p>
              )}
            </div>

            <PasswordRules met={requirements} />

            {error && (
              <Alert variant="destructive">
                <CircleAlert aria-hidden="true" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <Button
              type="submit"
              className={cn(ACTION, 'w-full')}
              disabled={!canSubmit || isLoading}
            >
              {isLoading ? (
                <>
                  <Spinner />
                  Creating Account...
                </>
              ) : (
                <>
                  <Check />
                  Create Account
                </>
              )}
            </Button>
          </form>
        </section>
      </div>
    </CentredSignInFrame>
  )
}

import {
  ArrowLeft,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Info,
  Lock,
  Mail,
  Shield,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { PasswordRules } from '@/components/sign-in/PasswordRules'
import { PlateTitle, SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import {
  ACTION,
  CAPTION,
  FIELD,
  FIELD_STACK,
  FORM_STACK,
  MICRO,
  RULE,
} from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

type Step = 'email' | 'method' | 'totp' | 'email_sent' | 'password'

interface PasswordRequirements {
  length: boolean
  uppercase: boolean
  lowercase: boolean
  number: boolean
  special: boolean
}

/** A verification method: one row, its glyph on a round tile, a chevron at the right. */
const METHOD_ROW =
  'flex w-full items-center gap-3 rounded-md border border-line bg-raised p-3 text-left transition-colors hover:bg-pressed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50'

export default function ResetPassword() {
  const [searchParams] = useSearchParams()
  const [step, setStep] = useState<Step>('email')
  const [email, setEmail] = useState('')
  const [totpCode, setTotpCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [token, setToken] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  // Password validation
  const [requirements, setRequirements] = useState<PasswordRequirements>({
    length: false,
    uppercase: false,
    lowercase: false,
    number: false,
    special: false,
  })
  const [passwordStrength, setPasswordStrength] = useState(0)

  // Check URL params for email link verification
  useEffect(() => {
    const urlToken = searchParams.get('token')
    const urlEmail = searchParams.get('email')
    const verified = searchParams.get('verified')
    const urlError = searchParams.get('error')

    // Handle errors from email link validation
    if (urlError) {
      const errorMessages: Record<string, string> = {
        invalid_link: 'Invalid reset link. Please request a new one.',
        expired_link: 'This reset link has expired. Please request a new one.',
        session_expired: 'Your session has expired. Please start the reset process again.',
        processing_error: 'An error occurred. Please try again.',
      }
      setError(errorMessages[urlError] || 'An error occurred.')
      return
    }

    // If coming from email link with valid token, skip to password step
    if (urlToken && urlEmail && verified === 'true') {
      setToken(urlToken)
      setEmail(urlEmail)
      setStep('password')
    }
  }, [searchParams])

  // Check password requirements
  useEffect(() => {
    const newReqs = {
      length: password.length >= 8,
      uppercase: /[A-Z]/.test(password),
      lowercase: /[a-z]/.test(password),
      number: /[0-9]/.test(password),
      special: /[!@#$%^&*]/.test(password),
    }
    setRequirements(newReqs)

    // Calculate strength
    let score = 0
    if (password.length >= 8) score += 20
    if (password.length >= 12) score += 10
    if (password.length >= 16) score += 10
    if (newReqs.uppercase) score += 15
    if (newReqs.lowercase) score += 15
    if (newReqs.number) score += 15
    if (newReqs.special) score += 15
    setPasswordStrength(score)
  }, [password])

  // Whether the two boxes agree; null until the second one has been typed in.
  const passwordsMatch = confirmPassword === '' ? null : password === confirmPassword

  const allRequirementsMet = Object.values(requirements).every(Boolean)
  const canSubmitPassword = allRequirementsMet && passwordsMatch === true

  const getStrengthLabel = () => {
    if (passwordStrength >= 80) return { label: 'Strong', color: 'text-profit' }
    if (passwordStrength >= 50) return { label: 'Medium', color: 'text-warning' }
    if (passwordStrength > 0) return { label: 'Weak', color: 'text-loss' }
    return { label: '', color: '' }
  }

  const handleEmailSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    setError('')

    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/auth/reset-password', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({ step: 'email', email }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        setStep('method')
      } else {
        setError(data.message || 'Email not found')
      }
    } catch {
      setError('Failed to process request')
    } finally {
      setLoading(false)
    }
  }

  const handleMethodSelect = async (method: 'totp' | 'email') => {
    setLoading(true)
    setError('')

    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/auth/reset-password', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({ step: `select_${method}`, email }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        if (method === 'totp') {
          setStep('totp')
        } else {
          setStep('email_sent')
        }
      } else {
        setError(data.message || 'Failed to select method')
      }
    } catch {
      setError('Failed to process request')
    } finally {
      setLoading(false)
    }
  }

  const handleTotpSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    setError('')

    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/auth/reset-password', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({ step: 'totp', email, totp_code: totpCode }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        setToken(data.token || '')
        setStep('password')
      } else {
        setError(data.message || 'Invalid TOTP code')
      }
    } catch {
      setError('Failed to verify code')
    } finally {
      setLoading(false)
    }
  }

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmitPassword) return

    setLoading(true)
    setError('')

    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/auth/reset-password', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({
          step: 'password',
          email,
          token,
          password,
          confirm_password: confirmPassword,
        }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        setSuccess('Password reset successfully! Redirecting to login...')
        showToast.success('Password reset successfully!')
        setTimeout(() => {
          window.location.href = '/login'
        }, 2000)
      } else {
        setError(data.message || 'Failed to reset password')
      }
    } catch {
      setError('Failed to reset password')
    } finally {
      setLoading(false)
    }
  }

  return (
    <SignInFrame>
      <SignInSplit
        head={<PlateTitle>Reset Password</PlateTitle>}
        panel={
          <div className={FORM_STACK}>
            {error && (
              <Alert variant="destructive">
                <CircleAlert />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            {success && (
              <Alert variant="profit">
                <CircleCheck />
                <AlertDescription>{success}</AlertDescription>
              </Alert>
            )}

            {/* Step 1: Email Form */}
            {step === 'email' && (
              <form onSubmit={handleEmailSubmit} className={FORM_STACK}>
                <div className={FIELD_STACK}>
                  <Label htmlFor="email">Email Address</Label>
                  <Input
                    id="email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="Enter your email"
                    required
                    autoFocus
                    className={FIELD}
                  />
                  <p className={CAPTION}>Enter the email address associated with your account</p>
                </div>
                <Button type="submit" className={cn(ACTION, 'w-full')} disabled={loading}>
                  {loading ? 'Processing...' : 'Continue'}
                </Button>
              </form>
            )}

            {/* Step 2: Choose Verification Method */}
            {step === 'method' && (
              <div className="flex flex-col gap-2">
                <div className="mb-3 flex flex-col gap-1">
                  <h3 className="text-base leading-6 font-semibold text-foreground">
                    Choose Verification Method
                  </h3>
                  <p className="text-sm leading-5 text-text-2">
                    How would you like to verify your identity?
                  </p>
                </div>

                <button
                  type="button"
                  onClick={() => handleMethodSelect('totp')}
                  disabled={loading}
                  className={METHOD_ROW}
                >
                  <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-ink text-on-ink">
                    <Shield aria-hidden="true" className="size-5" />
                  </span>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <h4 className="text-sm leading-5 font-medium text-foreground">
                      Authenticator App (TOTP)
                    </h4>
                    <p className={CAPTION}>
                      Use your authenticator app to generate a verification code
                    </p>
                  </div>
                  <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-text-3" />
                </button>

                <button
                  type="button"
                  onClick={() => handleMethodSelect('email')}
                  disabled={loading}
                  className={METHOD_ROW}
                >
                  <span className="flex size-10 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-foreground">
                    <Mail aria-hidden="true" className="size-5" />
                  </span>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <h4 className="text-sm leading-5 font-medium text-foreground">
                      Email Reset Link
                    </h4>
                    <p className={CAPTION}>Receive a password reset link via email</p>
                  </div>
                  <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-text-3" />
                </button>
              </div>
            )}

            {/* Step 3a: TOTP Verification */}
            {step === 'totp' && (
              <form onSubmit={handleTotpSubmit} className={FORM_STACK}>
                <div className={FIELD_STACK}>
                  <Label htmlFor="totp">TOTP Code</Label>
                  <Input
                    id="totp"
                    type="text"
                    inputMode="numeric"
                    value={totpCode}
                    onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    placeholder="000000"
                    pattern="[0-9]{6}"
                    maxLength={6}
                    className="h-11 text-center font-mono text-2xl tracking-[0.3em] md:text-2xl"
                    required
                    autoFocus
                  />
                  <p className={CAPTION}>Enter the 6-digit code from your authenticator app</p>
                </div>
                <Button
                  type="submit"
                  className={cn(ACTION, 'w-full')}
                  disabled={loading || totpCode.length !== 6}
                >
                  {loading ? 'Verifying...' : 'Verify Code'}
                </Button>
              </form>
            )}

            {/* Step 3b: Email Sent Confirmation */}
            {step === 'email_sent' && (
              <div className="flex flex-col gap-4">
                <div className="flex size-12 items-center justify-center rounded-full bg-profit-soft text-profit">
                  <Mail aria-hidden="true" className="size-5" />
                </div>
                <h3 className="text-base leading-6 font-semibold text-foreground">
                  Check Your Email
                </h3>
                <p className="text-sm leading-5 text-text-2">
                  We've sent a password reset link to{' '}
                  <strong className="font-semibold text-foreground">{email}</strong>. Click the link
                  in the email to continue resetting your password.
                </p>
                <Alert>
                  <Info />
                  <AlertDescription>
                    <strong className="font-medium">Didn't receive the email?</strong>
                    <ul className="mt-1 list-inside list-disc text-text-2 marker:text-text-3">
                      <li>Check your spam/junk folder</li>
                      <li>Make sure {email} is correct</li>
                      <li>The link expires in 1 hour</li>
                    </ul>
                  </AlertDescription>
                </Alert>
                <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                  <Button variant="outline" className={ACTION} onClick={() => setStep('method')}>
                    Try Different Method
                  </Button>
                  <Button className={ACTION} asChild>
                    <Link to="/login">Back to Login</Link>
                  </Button>
                </div>
              </div>
            )}

            {/* Step 4: New Password */}
            {step === 'password' && (
              <form onSubmit={handlePasswordSubmit} className={FORM_STACK}>
                <div className={FIELD_STACK}>
                  <Label htmlFor="password">New Password</Label>
                  <Input
                    id="password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter new password"
                    required
                    autoFocus
                    className={FIELD}
                  />
                  {/* The meter fills in the threshold colours; the label repeats its band in words. */}
                  <Progress value={passwordStrength} />
                  {password && (
                    <p className={cn(CAPTION, 'font-medium', getStrengthLabel().color)}>
                      {getStrengthLabel().label}
                    </p>
                  )}
                </div>

                <div className={FIELD_STACK}>
                  <Label htmlFor="confirmPassword">Confirm New Password</Label>
                  <Input
                    id="confirmPassword"
                    type="password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Confirm new password"
                    required
                    className={FIELD}
                  />
                  {passwordsMatch !== null && (
                    <p className={cn(CAPTION, passwordsMatch ? 'text-profit' : 'text-loss')}>
                      {passwordsMatch ? 'Passwords match' : 'Passwords do not match'}
                    </p>
                  )}
                </div>

                <PasswordRules met={requirements} />

                <Button
                  type="submit"
                  className={cn(ACTION, 'w-full')}
                  disabled={loading || !canSubmitPassword}
                >
                  <Lock />
                  {loading ? 'Resetting...' : 'Reset Password'}
                </Button>
              </form>
            )}

            <div className="flex items-center gap-3">
              <span className={cn('flex-1 border-t border-line', RULE)} />
              <span className={MICRO}>OR</span>
              <span className={cn('flex-1 border-t border-line', RULE)} />
            </div>

            <div className="text-center">
              <Link
                to="/login"
                className="inline-flex h-11 items-center gap-1 rounded-sm text-sm leading-5 text-foreground hover:text-text-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring lg:h-auto"
              >
                <ArrowLeft aria-hidden="true" className="size-4" />
                Back to Login
              </Link>
            </div>
          </div>
        }
      />
    </SignInFrame>
  )
}

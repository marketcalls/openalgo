import { ArrowLeft, CircleAlert, ExternalLink, Shield, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { fetchCSRFToken } from '@/api/client'
import { syncBrokerSession } from '@/components/auth/AuthSync'
import { BrokerAuthSignOut } from '@/components/auth/BrokerAuthSignOut'
import { MarkTile, PlateTitle, SignInFrame, SignInSplit } from '@/components/sign-in/SignInFrame'
import {
  ACTION,
  CAPTION,
  FIELD,
  FIELD_STACK,
  FORM_STACK,
  LEAD,
} from '@/components/sign-in/signInStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

// Field configuration type
interface FieldConfig {
  name: string
  label: string
  type: string
  placeholder: string
  pattern?: string
  maxLength?: number
  inputMode?: 'numeric' | 'text' | 'tel'
  prefix?: string
  hint?: string
  optional?: boolean
}

interface BrokerConfig {
  fields: FieldConfig[]
  callbackUrl?: string
  warning?: string
  hiddenFields?: Record<string, string>
}

// Broker-specific field configurations
const brokerFields: Record<string, BrokerConfig> = {
  fivepaisa: {
    fields: [
      {
        name: 'userid',
        label: 'Client ID / Mobile No',
        type: 'text',
        placeholder: 'Enter Client ID or Mobile Number',
      },
      { name: 'pin', label: 'PIN', type: 'password', placeholder: 'Enter your PIN' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'password',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
      },
    ],
    callbackUrl: '/fivepaisa/callback',
  },
  aliceblue: {
    fields: [
      {
        name: 'userid',
        label: 'User ID',
        type: 'text',
        placeholder: 'Enter your User ID (alphanumeric)',
      },
    ],
    callbackUrl: '/aliceblue/callback',
  },
  angel: {
    fields: [
      { name: 'userid', label: 'Client ID', type: 'text', placeholder: 'Enter your Client ID' },
      { name: 'pin', label: 'PIN', type: 'password', placeholder: 'Enter your PIN (min 4 digits)' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'Get TOTP from your authenticator app',
      },
    ],
    callbackUrl: '/angel/callback',
  },
  definedge: {
    fields: [
      {
        name: 'otp',
        label: 'OTP',
        type: 'password',
        placeholder: 'Enter OTP sent to your registered mobile/email',
        inputMode: 'numeric',
        hint: 'OTP has been sent to your registered mobile/email',
      },
    ],
    callbackUrl: '/definedge/callback',
  },
  firstock: {
    fields: [
      { name: 'userid', label: 'User ID', type: 'text', placeholder: 'Enter your User ID' },
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'password',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'Get TOTP from your authenticator app',
      },
    ],
    callbackUrl: '/firstock/callback',
  },
  indmoney: {
    fields: [
      {
        name: 'mpin',
        label: 'MPIN',
        type: 'password',
        placeholder: 'Enter your account MPIN',
        inputMode: 'numeric',
        hint: 'The MPIN you use to log in to INDstocks',
      },
      {
        name: 'totp',
        label: 'TOTP Code',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'Get TOTP from your authenticator app. Use a fresh code - a code that has already been submitted will be rejected.',
      },
    ],
    callbackUrl: '/indmoney/callback',
    warning:
      'Set up TOTP once at indstocks.com > API Trading > Access Tokens, and put the Client ID shown there in BROKER_API_KEY. Token generation is limited to 1 request per 60 seconds, and 5 wrong codes in 15 minutes locks it for 15 minutes.',
  },
  kotak: {
    fields: [
      {
        name: 'mobile',
        label: 'Mobile Number',
        type: 'tel',
        placeholder: 'Enter 10-digit mobile number',
        maxLength: 10,
        pattern: '[0-9]{10}',
        inputMode: 'numeric',
        prefix: '+91',
        hint: 'Mobile number registered with Kotak NEO',
      },
      {
        name: 'mpin',
        label: 'MPIN',
        type: 'password',
        placeholder: 'Enter 6-digit MPIN',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
      },
      {
        name: 'totp',
        label: 'TOTP Code',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
      },
    ],
    callbackUrl: '/kotak/callback',
    warning:
      'Make sure TOTP is registered in your Kotak NEO mobile app. Go to Settings > Security > Enable TOTP.',
  },
  motilal: {
    fields: [
      { name: 'userid', label: 'User ID', type: 'text', placeholder: 'Enter your User ID' },
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'dob',
        label: 'Date of Birth',
        type: 'text',
        placeholder: 'DD/MM/YYYY',
        hint: 'Format: DD/MM/YYYY',
      },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'password',
        placeholder: 'Enter TOTP (optional)',
        maxLength: 6,
        optional: true,
        hint: 'Leave blank to receive OTP via SMS/Email',
      },
    ],
    callbackUrl: '/motilal/callback',
  },
  mstock: {
    fields: [
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
      },
    ],
    callbackUrl: '/mstock/callback',
  },
  nubra: {
    fields: [
      {
        name: 'otp',
        label: 'OTP',
        type: 'text',
        placeholder: 'Enter 6-digit OTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'An OTP has been sent to your registered mobile number. For a new code, start the Nubra login again from the broker page.',
      },
    ],
    callbackUrl: '/nubra/callback',
  },
  samco: {
    fields: [
      {
        name: 'yob',
        label: 'Year of Birth',
        type: 'text',
        placeholder: 'YYYY',
        maxLength: 4,
        pattern: '[0-9]{4}',
        inputMode: 'numeric',
        hint: 'Client ID and Password are configured in environment',
      },
    ],
    callbackUrl: '/samco/callback',
  },
  shoonya: {
    fields: [
      { name: 'userid', label: 'User ID', type: 'text', placeholder: 'Enter your User ID' },
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'password',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'Get TOTP from your authenticator app',
      },
    ],
    callbackUrl: '/shoonya/callback',
  },
  sahi: {
    fields: [
      {
        name: 'totp',
        label: 'TOTP code',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
        hint: 'For a TOTP key, the code your authenticator app shows. Leave it blank for a Regular key you approved in the Sahi API Dashboard today.',
        optional: true,
      },
    ],
    callbackUrl: '/sahi/callback',
  },
  tradejini: {
    fields: [
      {
        name: 'password',
        label: 'PIN',
        type: 'password',
        placeholder: 'Enter your login PIN',
        hint: 'The PIN you use to log in to CubePlus, not your account password',
      },
      {
        name: 'twofa',
        label: '2FA Code / TOTP',
        type: 'text',
        placeholder: 'Enter your 2FA code or TOTP',
        hint: 'You can get TOTP from Tradejini web app under Profile > Security',
      },
    ],
    callbackUrl: '/tradejini/callback',
    hiddenFields: { twofatype: 'totp' },
  },
  zebu: {
    fields: [
      { name: 'userid', label: 'User ID', type: 'text', placeholder: 'Enter your User ID' },
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'totp',
        label: 'TOTP / DOB / PAN',
        type: 'password',
        placeholder: 'Enter TOTP (6 digits), DOB (DDMMYYYY), or PAN',
        hint: 'Enter 6-digit TOTP, Date of Birth (DDMMYYYY), or PAN number',
      },
    ],
    callbackUrl: '/zebu/callback',
  },
  default: {
    fields: [
      { name: 'userid', label: 'User ID', type: 'text', placeholder: 'Enter your User ID' },
      { name: 'password', label: 'Password', type: 'password', placeholder: 'Enter your Password' },
      {
        name: 'totp',
        label: 'TOTP',
        type: 'text',
        placeholder: 'Enter 6-digit TOTP',
        maxLength: 6,
        pattern: '[0-9]{6}',
        inputMode: 'numeric',
      },
    ],
  },
}

const brokerNames: Record<string, string> = {
  fivepaisa: '5Paisa',
  '5paisa': '5Paisa',
  aliceblue: 'AliceBlue',
  angel: 'Angel One',
  definedge: 'Definedge Securities',
  firstock: 'Firstock',
  indmoney: 'IndMoney (INDstocks)',
  kotak: 'Kotak NEO',
  motilal: 'Motilal Oswal',
  mstock: 'MStock',
  nubra: 'Nubra (Nuvama)',
  sahi: 'Sahi',
  samco: 'Samco',
  shoonya: 'Shoonya',
  tradejini: 'Tradejini',
  zebu: 'Zebu',
}

/** A link in the footer line: 44 tall on touch widths. */
const FOOTER_LINK =
  'inline-flex h-11 items-center gap-1 rounded-sm text-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:h-auto'

export default function BrokerTOTP() {
  const { broker } = useParams<{ broker: string }>()
  const navigate = useNavigate()
  const { login } = useAuthStore()
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [formData, setFormData] = useState<Record<string, string>>({})

  // Normalize broker name (handle 5paisa -> fivepaisa)
  const normalizedBroker = broker === '5paisa' ? 'fivepaisa' : broker
  const config =
    normalizedBroker && brokerFields[normalizedBroker]
      ? brokerFields[normalizedBroker]
      : brokerFields.default
  const brokerName = broker
    ? brokerNames[broker] || brokerNames[normalizedBroker || ''] || broker
    : 'Broker'

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setIsLoading(true)
    setError(null)

    // Validate broker parameter
    if (!broker && !normalizedBroker) {
      setError('Invalid broker selected.')
      setIsLoading(false)
      return
    }

    // Validate required fields (skip optional fields)
    const requiredFields = config.fields.filter((f) => !f.optional).map((f) => f.name)
    const missingFields = requiredFields.filter((f) => !formData[f]?.trim())
    if (missingFields.length > 0) {
      setError('Please fill in all required fields.')
      setIsLoading(false)
      return
    }

    try {
      const csrfToken = await fetchCSRFToken()

      const form = new FormData()

      // Add form fields
      Object.entries(formData).forEach(([key, value]) => {
        // Special handling for Kotak mobile - add +91 prefix
        if (normalizedBroker === 'kotak' && key === 'mobile') {
          form.append(key, `+91${value.trim()}`)
        } else {
          form.append(key, value.trim())
        }
      })

      // Add hidden fields if any
      if (config.hiddenFields) {
        Object.entries(config.hiddenFields).forEach(([key, value]) => {
          form.append(key, value)
        })
      }

      form.append('csrf_token', csrfToken)

      // Use custom callback URL or default pattern
      const callbackUrl = config.callbackUrl || `/${broker}/callback`

      const response = await fetch(callbackUrl, {
        method: 'POST',
        body: form,
        credentials: 'include',
      })

      // A sign-in succeeded only when the server says so: a reply can come back
      // with status 200 and an error in its body, and a failed status is never
      // a success whatever the body says.
      const data = await readJsonReply(response)

      if (data.status === 'success') {
        login(formData.userid || formData.mobile || '', broker || '')
        // No page reload follows, so load the API key, capabilities and app
        // mode now; without the key every order ticket stays disabled.
        if (!(await syncBrokerSession())) {
          setError(
            'Signed in, but OpenAlgo could not load the session, so orders stay disabled. Reload the page to finish.'
          )
          return
        }
        showToast.success('Authentication successful')
        navigate('/dashboard')
      } else {
        setError(data.message || 'Authentication failed. Please try again.')
      }
    } catch {
      setError('Authentication failed. Please check your credentials and try again.')
    } finally {
      setIsLoading(false)
    }
  }

  const handleInputChange = (name: string, value: string, field: FieldConfig) => {
    // Apply input filtering based on field type
    let filteredValue = value

    if (field.inputMode === 'numeric') {
      filteredValue = value.replace(/\D/g, '')
    }

    if (field.maxLength) {
      filteredValue = filteredValue.slice(0, field.maxLength)
    }

    setFormData((prev) => ({ ...prev, [name]: filteredValue }))
  }

  return (
    <SignInFrame>
      <SignInSplit
        head={
          <div className="flex flex-col gap-4 lg:gap-6">
            <Button
              variant="ghost"
              className="-ml-2.5 h-11 w-fit text-text-2 lg:h-8"
              onClick={() => navigate('/broker')}
            >
              <ArrowLeft />
              Back
            </Button>
            <div className="flex flex-col gap-3 lg:gap-4">
              {/* The tile sits before the title on a phone and above it from 1024. */}
              <div className="flex items-center gap-3 lg:flex-col lg:items-start lg:gap-6">
                <MarkTile icon={Shield} />
                <PlateTitle as="div">{brokerName} Login</PlateTitle>
              </div>
              <p className={LEAD}>Enter your credentials to authenticate with {brokerName}</p>
            </div>
          </div>
        }
        panel={
          <div className="flex flex-col gap-6">
            {/* Warning Alert if present */}
            {config.warning && (
              <Alert variant="warning">
                <TriangleAlert />
                <AlertDescription>{config.warning}</AlertDescription>
              </Alert>
            )}

            <form onSubmit={handleSubmit} className={FORM_STACK}>
              {config.fields.map((field) => (
                <div key={field.name} className={FIELD_STACK}>
                  <Label htmlFor={field.name}>
                    {field.label}
                    {field.optional && (
                      <span className="ml-1 font-normal text-text-3">(optional)</span>
                    )}
                  </Label>
                  <div className="relative">
                    {field.prefix && (
                      <span className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 font-mono text-sm text-text-2">
                        {field.prefix}
                      </span>
                    )}
                    <Input
                      id={field.name}
                      type={field.type}
                      inputMode={field.inputMode}
                      placeholder={field.placeholder}
                      value={formData[field.name] || ''}
                      onChange={(e) => handleInputChange(field.name, e.target.value, field)}
                      required={!field.optional}
                      disabled={isLoading}
                      maxLength={field.maxLength}
                      pattern={field.pattern}
                      autoComplete={
                        field.type === 'password'
                          ? 'current-password'
                          : field.inputMode === 'numeric'
                            ? 'one-time-code'
                            : 'off'
                      }
                      className={cn(
                        FIELD,
                        field.prefix && 'pl-12',
                        // Codes and phone numbers are figures: mono, so each digit sits in its column.
                        (field.inputMode === 'numeric' || field.inputMode === 'tel') &&
                          'font-mono placeholder:font-sans'
                      )}
                    />
                  </div>
                  {field.hint && <p className={CAPTION}>{field.hint}</p>}
                </div>
              ))}

              {error && (
                <Alert variant="destructive">
                  <CircleAlert />
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}

              <Button type="submit" className={cn(ACTION, 'w-full')} disabled={isLoading}>
                {isLoading ? (
                  <>
                    <Spinner />
                    Authenticating...
                  </>
                ) : (
                  <>
                    <Shield />
                    Authenticate
                  </>
                )}
              </Button>
            </form>

            <div className="flex flex-col gap-3 text-sm leading-5">
              <p className="text-xs leading-4 text-text-3">
                Your credentials are securely transmitted and encrypted.
              </p>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-0">
                <Link to="/broker" className={FOOTER_LINK}>
                  <ArrowLeft aria-hidden="true" className="size-3.5" />
                  Back to Broker Selection
                </Link>
                <a
                  href="https://docs.openalgo.in"
                  target="_blank"
                  rel="noopener noreferrer"
                  className={FOOTER_LINK}
                >
                  Documentation
                  <ExternalLink aria-hidden="true" className="size-3.5" />
                </a>
                <BrokerAuthSignOut className="h-11 md:h-auto" />
              </div>
            </div>
          </div>
        }
      />
    </SignInFrame>
  )
}

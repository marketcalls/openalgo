import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'

/** Which of the five password rules a typed password meets. */
export interface PasswordRuleState {
  length: boolean
  uppercase: boolean
  lowercase: boolean
  number: boolean
  special: boolean
}

const RULES: { key: keyof PasswordRuleState; label: string }[] = [
  { key: 'length', label: 'Minimum 8 characters' },
  { key: 'uppercase', label: 'At least 1 uppercase letter (A-Z)' },
  { key: 'lowercase', label: 'At least 1 lowercase letter (a-z)' },
  { key: 'number', label: 'At least 1 number (0-9)' },
  { key: 'special', label: 'At least 1 special character (!@#$%^&*)' },
]

/**
 * The five rules for a new password on Setup and Reset Password. A met rule
 * shows its tick in the profit colour and its words in full text colour; an
 * unmet one stays quiet with its tick hidden.
 */
export function PasswordRules({ met }: { met: PasswordRuleState }) {
  return (
    <div className="rounded-md border border-line bg-raised px-4 py-3">
      {RULES.map((rule) => (
        <div
          key={rule.key}
          className={cn(
            'flex min-h-6 items-center gap-2 text-sm leading-5 transition-colors',
            met[rule.key] ? 'text-foreground' : 'text-text-2'
          )}
        >
          <Check
            aria-hidden="true"
            className={cn('size-4 text-profit', met[rule.key] ? 'opacity-100' : 'opacity-0')}
          />
          <span>{rule.label}</span>
        </div>
      ))}
    </div>
  )
}

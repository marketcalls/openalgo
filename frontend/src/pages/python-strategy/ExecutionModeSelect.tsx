import { useId } from 'react'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { cn } from '@/lib/utils'
import type { ExecutionMode } from '@/types/python-strategy'
import { FIELD, FIELD_HINT } from './parts/styles'

export function ExecutionModeSelect({
  value,
  strategyName,
  disabled,
  onChange,
}: {
  value: ExecutionMode
  strategyName?: string
  disabled?: boolean
  onChange: (mode: ExecutionMode) => void
}) {
  const id = useId()
  return (
    <div
      className={strategyName ? 'mt-2 flex min-w-0 flex-col gap-1' : 'flex min-w-0 flex-col gap-2'}
    >
      <Label htmlFor={id} className={strategyName ? FIELD_HINT : undefined}>
        Execution mode
        {strategyName && <span className="sr-only"> for {strategyName}</span>}
      </Label>
      <NativeSelect
        id={id}
        className={cn(FIELD, strategyName && 'xl:h-7 xl:text-xs')}
        aria-describedby={value !== 'default' ? `${id}-hint` : undefined}
        disabled={disabled}
        value={value}
        onChange={(event) => {
          const next = event.target.value as ExecutionMode
          if (next !== 'sandbox' && !window.confirm('This mode can send real orders. Continue?'))
            return
          onChange(next)
        }}
      >
        <option value="default">Account default</option>
        <option value="sandbox">Sandbox</option>
        <option value="live">Live</option>
      </NativeSelect>
      {value !== 'default' && (
        <p id={`${id}-hint`} className={cn(FIELD_HINT, '[overflow-wrap:anywhere]')}>
          Use OPENALGO_API_KEY from the environment. Hardcoded keys follow the account default.
          {value === 'live' && ' Live sends real orders even when the account is in Sandbox.'}
        </p>
      )}
    </div>
  )
}

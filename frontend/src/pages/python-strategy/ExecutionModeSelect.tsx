import type { ExecutionMode } from '@/types/python-strategy'

export function ExecutionModeSelect({
  value,
  disabled,
  onChange,
}: {
  value: ExecutionMode
  disabled?: boolean
  onChange: (mode: ExecutionMode) => void
}) {
  return (
    <div className="space-y-1 text-sm">
      <label className="flex items-center justify-between gap-2">
        Execution mode
        <select
          className="rounded-md border bg-background px-3 py-2 disabled:opacity-70"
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
        </select>
      </label>
      {value !== 'default' && (
        <p className="text-xs text-muted-foreground">
          Use OPENALGO_API_KEY from the environment. Hardcoded keys follow the account default.
          {value === 'live' && ' Live sends real orders even when the account is in Sandbox.'}
        </p>
      )}
    </div>
  )
}

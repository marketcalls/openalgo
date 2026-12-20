import { ChevronDown, Clock, FileCode, Info, Upload } from 'lucide-react'
import { useEffectEvent, useLayoutEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useStrategyExchanges } from '@/hooks/useStrategyExchanges'
import { TABLET_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { CRYPTO_EXCHANGE_VALUE, type ParameterRow, toParameters } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { DayChips } from './parts/DayChips'
import { PyBand } from './parts/PyBand'
import {
  FIELD,
  FIELD_ERROR,
  FIELD_HINT,
  INSET,
  RULE,
  SECTION_HEADER,
  SUBMIT_BAR,
} from './parts/styles'
import { ALL_DAY_START, ALL_DAYS, RunAllDaySwitch } from './RunAllDaySwitch'
import { ParameterFields } from './StrategyParameters'

const EXAMPLE_STRATEGY = `"""
Example OpenAlgo Strategy
This is a minimal example showing how to use the OpenAlgo Python SDK.
"""

import os
import time
from openalgo import api

# Get API key from environment variable
API_KEY = os.getenv('OPENALGO_API_KEY')

# Initialize the API client
client = api(
    api_key=API_KEY,
    host_url="http://127.0.0.1:5000"
)

def main():
    """Main strategy logic"""
    print("Strategy started")

    # Example: Get account funds
    funds = client.funds()
    print(f"Available funds: {funds}")

    # Your trading logic here
    while True:
        # Check market conditions
        # Place orders based on your strategy
        # ...

        time.sleep(60)  # Check every minute

if __name__ == "__main__":
    main()
`

export default function NewPythonStrategy() {
  const navigate = useNavigate()
  // From 768 the buttons sit above the template; on a phone they are pinned below it.
  const tabletUp = useMediaQuery(TABLET_UP_QUERY)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [parameters, setParameters] = useState<ParameterRow[]>([])
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [loading, setLoading] = useState(false)
  const [showExample, setShowExample] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})

  // Exchange drives the holiday/session calendar
  const [exchange, setExchange] = useState<string>('NSE')

  // Schedule fields with defaults (Mon-Fri, 9:00 AM - 4:00 PM IST)
  const [startTime, setStartTime] = useState('09:00')
  const [stopTime, setStopTime] = useState('16:00')
  const [selectedDays, setSelectedDays] = useState<string[]>(['mon', 'tue', 'wed', 'thu', 'fri'])
  // A crypto strategy runs around the clock unless the trader says otherwise.
  const [runAllDay, setRunAllDay] = useState(true)

  const { exchanges, defaultExchange, getWindow, isLoading } = useStrategyExchanges()
  const isCrypto = exchange === CRYPTO_EXCHANGE_VALUE
  const allDay = isCrypto && runAllDay

  // When exchange changes, prefill the schedule with that exchange's session
  // window from the market calendar DB. Never hardcode a window here: a stale
  // constant would silently cut a strategy short (an NFO script stopped at
  // 15:30 misses the last fifteen minutes of the F&O session, which runs to 15:45).
  const applyExchange = (value: string) => {
    setExchange(value)
    const session = getWindow(value)
    if (session) {
      setStartTime(session.start)
      setStopTime(session.stop)
    }
    setSelectedDays(
      value === CRYPTO_EXCHANGE_VALUE
        ? ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
        : ['mon', 'tue', 'wed', 'thu', 'fri']
    )
  }

  // The dropdown offers only what the broker trades, so start on the broker's
  // own default: CRYPTO on a crypto broker, where NSE would pause the strategy
  // on every NSE holiday. Once the trader picks one, their choice stands.
  //
  // A layout effect, so the move lands in the same commit as the list. With a
  // plain effect there was one commit where the dropdown, having lost NSE as an
  // option, already read CRYPTO while the form was still on NSE with no Run
  // 24/7 switch; a test caught that moment in CI.
  const exchangeChosen = useRef(false)
  // Applied when the list arrives: the form's current exchange is read at
  // that moment, not followed.
  const applyDefaultExchange = useEffectEvent((next: string) => {
    if (next !== exchange) applyExchange(next)
  })
  useLayoutEffect(() => {
    if (isLoading || exchangeChosen.current) return
    applyDefaultExchange(defaultExchange)
  }, [isLoading, defaultExchange])

  const handleExchangeChange = (value: string) => {
    exchangeChosen.current = true
    applyExchange(value)
  }

  const handleDayToggle = (day: string) => {
    setSelectedDays((prev) => (prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day]))
  }

  const validateForm = () => {
    const newErrors: Record<string, string> = {}

    if (!name.trim()) {
      newErrors.name = 'Strategy name is required'
    } else if (name.length < 3 || name.length > 50) {
      newErrors.name = 'Name must be between 3 and 50 characters'
    } else if (!/^[a-zA-Z0-9\s\-_]+$/.test(name)) {
      newErrors.name = 'Name can only contain letters, numbers, spaces, hyphens, and underscores'
    }

    if (!file) {
      newErrors.file = 'Please select a Python file'
    } else if (!file.name.endsWith('.py')) {
      newErrors.file = 'File must be a Python file (.py)'
    }

    // Schedule validation. A 24/7 strategy has no times or days to check.
    if (!allDay) {
      if (!startTime) {
        newErrors.startTime = 'Start time is required'
      }
      if (!stopTime) {
        newErrors.stopTime = 'Stop time is required'
      } else if (isCrypto && stopTime === startTime) {
        // Crypto only: Indian exchange schedules are validated as before.
        newErrors.stopTime =
          'Stop time cannot be the same as the start time. To never stop, turn on Run 24/7.'
      }
      if (selectedDays.length === 0) {
        newErrors.days = 'Select at least one day'
      }
    }

    setErrors(newErrors)
    return Object.keys(newErrors).length === 0
  }

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFile = e.target.files?.[0]
    if (selectedFile) {
      // Validate file extension
      if (!selectedFile.name.endsWith('.py')) {
        showToast.error('Please select a Python file (.py)', 'pythonStrategy')
        return
      }
      // Validate file size (max 1MB for Python scripts)
      const maxSizeBytes = 1024 * 1024 // 1MB
      if (selectedFile.size > maxSizeBytes) {
        showToast.error('File size must be less than 1MB', 'pythonStrategy')
        return
      }
      setFile(selectedFile)
      // Auto-fill name from file name if empty
      if (!name) {
        const baseName = selectedFile.name.replace('.py', '').replace(/_/g, ' ')
        setName(baseName.charAt(0).toUpperCase() + baseName.slice(1))
      }
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (!validateForm()) {
      showToast.error('Please fix the form errors', 'pythonStrategy')
      return
    }

    try {
      setLoading(true)
      // Upload strategy with schedule (schedule is mandatory)
      const response = await pythonStrategyApi.uploadStrategy(name, file!, {
        start_time: allDay ? ALL_DAY_START : startTime,
        stop_time: allDay ? null : stopTime,
        days: allDay ? ALL_DAYS : selectedDays,
        exchange,
        ...(parameters.length ? { parameters: toParameters(parameters) } : {}),
      })

      if (response.status === 'success') {
        showToast.success('Strategy uploaded with schedule', 'pythonStrategy')
        navigate('/python')
      } else {
        showToast.error(response.message || 'Failed to upload strategy', 'pythonStrategy')
      }
    } catch (error: unknown) {
      const errorMessage = error instanceof Error ? error.message : 'Failed to upload strategy'
      showToast.error(errorMessage, 'pythonStrategy')
    } finally {
      setLoading(false)
    }
  }

  // Submit: pinned above the bottom bar on a phone. It is placed where it is
  // drawn, under the template on a phone and above it from 768, so Tab and a
  // screen reader follow the screen.
  const submitBar = (
    <div className={cn(SUBMIT_BAR, INSET, RULE)}>
      <Button
        type="button"
        variant="outline"
        className={cn(FIELD, 'max-md:flex-1 md:px-4')}
        onClick={() => navigate('/python')}
      >
        Cancel
      </Button>
      <Button type="submit" className={cn(FIELD, 'max-md:flex-1 md:px-4')} disabled={loading}>
        {loading ? 'Uploading...' : 'Upload Strategy'}
      </Button>
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PyBand
        title="Add Python Strategy"
        back
        context={
          <p className="text-text-2 min-w-0 text-sm leading-5 md:truncate">
            Upload a Python script to run as an automated trading strategy
          </p>
        }
      />

      <form onSubmit={handleSubmit} className="bg-surface flex flex-col">
        {/* Upload Strategy */}
        <div className={cn(SECTION_HEADER, INSET, RULE)}>
          <h2 className="text-foreground text-sm leading-5 font-semibold">Upload Strategy</h2>
          <p className="text-text-2 text-xs leading-4">
            Select your Python script file and give it a name
          </p>
        </div>

        <div className="grid lg:grid-cols-2">
          {/* The script and its exchange */}
          <div
            className={cn(
              'flex min-w-0 flex-col gap-6 p-3 md:p-6 lg:border-r lg:border-line',
              RULE
            )}
          >
            <Alert className="bg-raised">
              <Info className="h-4 w-4" />
              <AlertDescription className="text-text-2">
                Your Python script should use the{' '}
                <code className="text-foreground font-mono font-medium">openalgo</code> SDK. Install
                it with:{' '}
                <code className="text-foreground font-mono font-medium">pip install openalgo</code>
              </AlertDescription>
            </Alert>

            {/* Strategy Name */}
            <div className="flex flex-col gap-2">
              <Label htmlFor="name">Strategy Name</Label>
              <Input
                id="name"
                placeholder="My Trading Strategy"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className={cn(FIELD, errors.name && 'border-loss')}
              />
              {errors.name && <p className={FIELD_ERROR}>{errors.name}</p>}
              <p className={FIELD_HINT}>A descriptive name for your strategy</p>
            </div>

            {/* File Upload: the label names the hidden file input */}
            <div className="flex flex-col gap-2">
              <Label htmlFor="file">Python Script</Label>
              <input
                ref={fileInputRef}
                id="file"
                type="file"
                accept=".py"
                className="hidden"
                onChange={handleFileChange}
              />
              <button
                type="button"
                className={cn(
                  'bg-raised border-edge hover:border-line-strong flex min-h-24 w-full cursor-pointer items-center justify-center rounded-md border p-4 text-center transition-colors duration-120 ease-out motion-reduce:transition-none',
                  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
                  errors.file && 'border-loss hover:border-loss'
                )}
                onClick={() => fileInputRef.current?.click()}
              >
                {file ? (
                  <span className="flex items-center justify-center gap-3">
                    <FileCode aria-hidden="true" className="text-text-2 h-5 w-5 shrink-0" />
                    <span className="flex min-w-0 flex-col text-left">
                      <span className="text-foreground font-mono text-sm leading-5 font-medium [overflow-wrap:anywhere]">
                        {file.name}
                      </span>
                      <span className="text-text-2 font-mono text-xs leading-4">
                        {(file.size / 1024).toFixed(2)} KB
                      </span>
                    </span>
                  </span>
                ) : (
                  <span className="flex flex-col items-center gap-1">
                    <Upload aria-hidden="true" className="text-text-2 mb-1 h-5 w-5" />
                    <span className="text-foreground text-sm leading-5">
                      Click to select a Python file (.py)
                    </span>
                    <span className="text-text-3 text-xs leading-4">Maximum file size: 1MB</span>
                  </span>
                )}
              </button>
              {errors.file && <p className={FIELD_ERROR}>{errors.file}</p>}
            </div>

            <fieldset className="min-w-0" disabled={loading}>
              <legend className="mb-2 text-sm font-medium">
                Environment / Parameters (optional)
              </legend>
              <ParameterFields rows={parameters} onChange={setParameters} />
            </fieldset>

            {/* Exchange Section */}
            <div className="flex flex-col gap-2">
              <Label htmlFor="exchange">Exchange</Label>
              <NativeSelect
                id="exchange"
                value={exchange}
                onChange={(e) => handleExchangeChange(e.target.value)}
                className={FIELD}
              >
                {exchanges.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </NativeSelect>
              <p className={FIELD_HINT}>
                Drives the holiday calendar and effective trading window for this strategy. Each
                exchange has its own holiday list and per-date session timings (e.g. MCX may run a
                partial 17:00-23:55 session on a date when NSE/BSE are fully closed — the host
                follows whatever the calendar DB says, not a hardcoded "evening" rule). CRYPTO
                ignores holidays entirely.
              </p>
            </div>
          </div>

          {/* Schedule Section */}
          <div
            className={cn(
              'flex min-w-0 flex-col gap-6 border-t border-line p-3 md:p-6 lg:border-t-0',
              RULE
            )}
          >
            <div className="flex flex-col gap-1">
              <h3 className="text-foreground flex items-center gap-2 text-base leading-6 font-semibold">
                <Clock aria-hidden="true" className="text-text-2 h-4 w-4" />
                Schedule
              </h3>
              <p className="text-text-2 text-sm leading-5">
                {isCrypto
                  ? 'CRYPTO trades 24/7. Run the strategy around the clock, or limit it to set hours.'
                  : 'Configure when this strategy should run. All times are in IST.'}
              </p>
            </div>

            {isCrypto && <RunAllDaySwitch checked={runAllDay} onCheckedChange={setRunAllDay} />}

            {/* Times and days: a 24/7 strategy has neither. */}
            {!allDay && (
              <>
                <div className="grid grid-cols-2 gap-3 md:gap-4">
                  <div className="flex min-w-0 flex-col gap-2">
                    <Label htmlFor="startTime">Start Time (IST)</Label>
                    <Input
                      id="startTime"
                      type="time"
                      value={startTime}
                      onChange={(e) => setStartTime(e.target.value)}
                      className={cn(FIELD, 'font-mono', errors.startTime && 'border-loss')}
                    />
                    {errors.startTime && <p className={FIELD_ERROR}>{errors.startTime}</p>}
                  </div>
                  <div className="flex min-w-0 flex-col gap-2">
                    <Label htmlFor="stopTime">Stop Time (IST)</Label>
                    <Input
                      id="stopTime"
                      type="time"
                      value={stopTime}
                      onChange={(e) => setStopTime(e.target.value)}
                      className={cn(FIELD, 'font-mono', errors.stopTime && 'border-loss')}
                    />
                    {errors.stopTime && <p className={FIELD_ERROR}>{errors.stopTime}</p>}
                  </div>
                </div>

                {/* Day Selection */}
                <div className="flex flex-col gap-2">
                  <Label>Schedule Days</Label>
                  <DayChips selected={selectedDays} onToggle={handleDayToggle} />
                  {errors.days && <p className={FIELD_ERROR}>{errors.days}</p>}
                  <p className={FIELD_HINT}>
                    Select the days when this strategy should run. Weekends can be enabled for
                    special trading sessions.
                  </p>
                </div>
              </>
            )}
          </div>
        </div>

        {tabletUp ? submitBar : null}

        {/* Example Strategy */}
        <Collapsible
          open={showExample}
          onOpenChange={setShowExample}
          className={cn('border-b border-line', RULE)}
        >
          <CollapsibleTrigger asChild>
            <Button
              variant="ghost"
              className={cn(
                'h-14 w-full justify-between rounded-none md:h-10 hover:bg-raised',
                INSET
              )}
            >
              <span className="text-foreground flex items-center gap-2 text-sm leading-5 font-semibold">
                <FileCode aria-hidden="true" className="text-text-2 h-4 w-4" />
                Example Strategy Template
              </span>
              <span className="text-text-2 flex items-center gap-1 text-sm font-normal">
                {showExample ? 'Hide' : 'Show'}
                <ChevronDown
                  aria-hidden="true"
                  className={cn(
                    'h-4 w-4 transition-transform duration-120 motion-reduce:transition-none',
                    showExample && 'rotate-180'
                  )}
                />
              </span>
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className={cn('flex flex-col items-start gap-3 pb-3 md:pb-4', INSET)}>
              <pre className="bg-raised border-line text-foreground w-full overflow-x-auto rounded-md border p-3 font-mono text-xs leading-5 md:p-4">
                {EXAMPLE_STRATEGY}
              </pre>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-11 px-4 max-md:w-full md:h-7 md:px-[9px]"
                onClick={() => {
                  navigator.clipboard.writeText(EXAMPLE_STRATEGY)
                  showToast.success('Copied to clipboard', 'clipboard')
                }}
              >
                Copy Template
              </Button>
            </div>
          </CollapsibleContent>
        </Collapsible>

        {tabletUp ? null : submitBar}
      </form>
    </div>
  )
}

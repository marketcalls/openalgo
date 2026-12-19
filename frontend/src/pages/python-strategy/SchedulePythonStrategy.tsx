import { AlertTriangle, ChevronDown, Clock, Info } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { useStrategyExchanges } from '@/hooks/useStrategyExchanges'
import { cn } from '@/lib/utils'
import type { PythonStrategy } from '@/types/python-strategy'
import { CRYPTO_EXCHANGE_VALUE } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { DayChips } from './parts/DayChips'
import { PyBand } from './parts/PyBand'
import { FIELD, FIELD_HINT, INSET, NATIVE_SELECT, RULE, SELECT_CHEVRON } from './parts/styles'
import { ALL_DAY_START, ALL_DAYS, RunAllDaySwitch } from './RunAllDaySwitch'

// The quick picks: three equal 44 targets on a phone, 36 on a tablet, 28 on desktop.
const QUICK_SELECT =
  'h-11 flex-1 px-4 text-sm md:h-9 md:flex-none md:px-3 xl:h-7 xl:px-[9px] xl:text-xs'

export default function SchedulePythonStrategy() {
  const { strategyId } = useParams<{ strategyId: string }>()
  const navigate = useNavigate()
  const [strategy, setStrategy] = useState<PythonStrategy | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [exchange, setExchange] = useState<string>('NSE')
  const [startTime, setStartTime] = useState('09:15')
  const [stopTime, setStopTime] = useState('15:30')
  const [selectedDays, setSelectedDays] = useState<string[]>(['mon', 'tue', 'wed', 'thu', 'fri'])
  const [runAllDay, setRunAllDay] = useState(false)

  const { exchanges: brokerExchanges, getWindow } = useStrategyExchanges()
  const isCrypto = exchange === CRYPTO_EXCHANGE_VALUE
  const allDay = isCrypto && runAllDay
  const sessionWindow = getWindow(exchange)
  // The list is the broker's, but a strategy saved before it was may carry an
  // exchange outside it. Keep that one on offer, or the dropdown would show a
  // different exchange from the one the strategy really runs on.
  const exchanges =
    strategy?.exchange && !brokerExchanges.some((e) => e.value === strategy.exchange)
      ? [
          ...brokerExchanges,
          {
            value: strategy.exchange,
            label: strategy.exchange,
            description: null,
            start_time: null,
            end_time: null,
            window: null,
            is_24x7: strategy.exchange === CRYPTO_EXCHANGE_VALUE,
          },
        ]
      : brokerExchanges

  useEffect(() => {
    // Set when another strategy is opened or the page goes, so a late reply
    // cannot prefill this form with a different strategy's schedule.
    let cancelled = false
    const fetchStrategy = async () => {
      if (!strategyId) return
      try {
        setLoading(true)
        const data = await pythonStrategyApi.getStrategy(strategyId)
        if (cancelled) return
        setStrategy(data)
        // Pre-fill with existing schedule (schedule is always enabled)
        if (data.exchange) setExchange(data.exchange)
        if (data.schedule_start_time) setStartTime(data.schedule_start_time)
        if (data.schedule_stop_time) setStopTime(data.schedule_stop_time)
        if (data.schedule_days?.length) setSelectedDays(data.schedule_days)
        // A crypto strategy saved with no stop time is one that runs 24/7.
        setRunAllDay(data.exchange === CRYPTO_EXCHANGE_VALUE && !data.schedule_stop_time)
      } catch (_error) {
        if (cancelled) return
        showToast.error('Failed to load strategy', 'pythonStrategy')
        navigate('/python')
      } finally {
        // react-doctor-disable-next-line react-doctor/no-loading-flag-reset-outside-finally -- this is the finally; a cancelled run leaves the flag to the run that replaced it, whose own finally lowers it
        if (!cancelled) setLoading(false)
      }
    }
    fetchStrategy()
    return () => {
      cancelled = true
    }
  }, [strategyId, navigate])

  const handleDayToggle = (day: string) => {
    setSelectedDays((prev) => (prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day]))
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()

    if (!strategyId) return
    // A 24/7 strategy has no times or days to check.
    if (!allDay) {
      if (selectedDays.length === 0) {
        showToast.error('Please select at least one day', 'pythonStrategy')
        return
      }
      if (!startTime) {
        showToast.error('Start time is required', 'pythonStrategy')
        return
      }
      if (!stopTime) {
        showToast.error('Stop time is required', 'pythonStrategy')
        return
      }
      // Crypto only: Indian exchange schedules are validated as before.
      if (isCrypto && stopTime === startTime) {
        showToast.error(
          'Stop time cannot be the same as the start time. To never stop, turn on Run 24/7.',
          'pythonStrategy'
        )
        return
      }
    }

    try {
      setSaving(true)
      const response = await pythonStrategyApi.scheduleStrategy(strategyId, {
        start_time: allDay ? ALL_DAY_START : startTime,
        stop_time: allDay ? null : stopTime,
        days: allDay ? ALL_DAYS : selectedDays,
        exchange,
      })

      if (response.status === 'success') {
        showToast.success('Schedule saved successfully', 'pythonStrategy')
        navigate('/python')
      } else {
        showToast.error(response.message || 'Failed to save schedule', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to save schedule', 'pythonStrategy')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <PyBand title="Edit Schedule" back context={<Skeleton className="h-4 w-40" />} />
        <div aria-hidden="true" className="flex flex-col gap-6 p-3 md:p-6">
          <Skeleton className="h-4 w-32" />
          <div className="grid gap-6 lg:grid-cols-3">
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
            <Skeleton className="h-9" />
          </div>
          <Skeleton className="h-9" />
        </div>
      </div>
    )
  }

  if (!strategy) {
    return null
  }

  const nameInBand = (
    <span className="text-foreground min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere] md:text-sm md:leading-5 md:font-medium">
      {strategy.name}
    </span>
  )

  if (strategy.status === 'running') {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <PyBand title="Edit Schedule" back context={nameInBand} />
        <div className="p-3 xl:p-4">
          {/* Drawn as a warning, but it stays static text: a note, not a live alert. */}
          <Alert variant="warning" role="note">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              Cannot modify schedule while strategy is running. Please stop the strategy first.
            </AlertDescription>
          </Alert>
        </div>
      </div>
    )
  }

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PyBand title="Edit Schedule" back context={nameInBand} />

      <form onSubmit={handleSubmit} className="bg-surface flex flex-col">
        {/* Schedule Settings */}
        <div
          className={cn(
            'flex flex-col gap-0.5 border-b border-line py-2.5 md:h-10 md:flex-row md:items-baseline md:gap-2 md:py-0 md:pt-[11px]',
            INSET,
            RULE
          )}
        >
          <h2 className="text-foreground text-sm leading-5 font-semibold">Schedule Settings</h2>
          <p className="text-text-2 text-xs leading-4">
            Set when the strategy should automatically start and stop (IST)
          </p>
        </div>

        <div className="flex flex-col gap-6 p-3 md:p-6">
          <div className="grid gap-x-6 gap-y-4 lg:grid-cols-3">
            {/* Exchange */}
            <div className="flex min-w-0 flex-col gap-2 lg:row-span-3">
              <Label htmlFor="exchange">Exchange</Label>
              <div className="relative">
                <select
                  id="exchange"
                  value={exchange}
                  onChange={(e) => {
                    setExchange(e.target.value)
                    // Moving a strategy to CRYPTO offers it the full day by default.
                    if (e.target.value === CRYPTO_EXCHANGE_VALUE) setRunAllDay(true)
                  }}
                  className={NATIVE_SELECT}
                >
                  {exchanges.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <ChevronDown aria-hidden="true" className={SELECT_CHEVRON} />
              </div>
              <p className={FIELD_HINT}>
                {isCrypto
                  ? 'CRYPTO trades 24/7. Run the strategy around the clock, or limit it to set hours.'
                  : 'Drives holiday awareness for this strategy. Each exchange has its own holiday list and per-date session timings (e.g. on 14-Apr-2026 NSE/BSE are closed but MCX runs 17:00-23:55 per the calendar DB). SPECIAL_SESSION entries also override weekend rejects (e.g. Sunday Muhurat).'}
              </p>
            </div>

            {isCrypto && (
              <div className="min-w-0 lg:col-span-2">
                <RunAllDaySwitch checked={runAllDay} onCheckedChange={setRunAllDay} />
              </div>
            )}

            {/* Times and days: a 24/7 strategy has neither. */}
            {!allDay && (
              <>
                <div className="grid min-w-0 grid-cols-2 gap-3 md:gap-6 lg:col-span-2">
                  <div className="flex min-w-0 flex-col gap-2">
                    <Label htmlFor="start_time">
                      <Clock className="text-text-2 h-4 w-4" />
                      Start Time (IST)
                    </Label>
                    <Input
                      id="start_time"
                      type="time"
                      value={startTime}
                      onChange={(e) => setStartTime(e.target.value)}
                      className={cn(FIELD, 'font-mono')}
                      required
                    />
                  </div>
                  <div className="flex min-w-0 flex-col gap-2">
                    <Label htmlFor="stop_time">
                      <Clock className="text-text-2 h-4 w-4" />
                      Stop Time (IST)
                    </Label>
                    <Input
                      id="stop_time"
                      type="time"
                      value={stopTime}
                      onChange={(e) => setStopTime(e.target.value)}
                      className={cn(FIELD, 'font-mono')}
                      required
                    />
                  </div>
                </div>
                {sessionWindow && !isCrypto && (
                  // A hint that changes with the exchange: a note, not a live alert, so a
                  // screen reader does not break in each time the exchange moves.
                  <Alert variant="info" role="note" className="min-w-0 lg:col-span-2">
                    <Info className="h-4 w-4" />
                    <AlertDescription>
                      {exchange} trades {sessionWindow.start} - {sessionWindow.stop} IST today. The
                      strategy is stopped at whichever comes first, your stop time or the session
                      close.
                    </AlertDescription>
                  </Alert>
                )}
              </>
            )}
          </div>

          {!allDay && (
            <div className={cn('flex flex-col gap-2 border-t border-line pt-6', RULE)}>
              {/* Days Selection */}
              <Label>Days to Run</Label>
              <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
                <DayChips selected={selectedDays} onToggle={handleDayToggle} />

                {/* Quick Select */}
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className={QUICK_SELECT}
                    onClick={() => setSelectedDays(['mon', 'tue', 'wed', 'thu', 'fri'])}
                  >
                    Weekdays
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className={QUICK_SELECT}
                    onClick={() => setSelectedDays(['sat', 'sun'])}
                  >
                    Weekend
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className={QUICK_SELECT}
                    onClick={() =>
                      setSelectedDays(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'])
                    }
                  >
                    Every Day
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Submit: pinned above the bottom bar on a phone */}
        <div
          className={cn(
            'bg-surface flex gap-2 border-t border-b border-line py-3 max-md:sticky max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))] max-md:z-20 md:justify-end md:py-2',
            INSET,
            RULE
          )}
        >
          <Button
            type="button"
            variant="outline"
            className={cn(FIELD, 'max-md:flex-1 md:px-4')}
            onClick={() => navigate('/python')}
          >
            Cancel
          </Button>
          <Button type="submit" className={cn(FIELD, 'max-md:flex-1 md:px-4')} disabled={saving}>
            {saving ? 'Saving...' : 'Save Schedule'}
          </Button>
        </div>
      </form>
    </div>
  )
}

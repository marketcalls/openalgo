import { ArrowLeft, Calendar, Clock } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { useStrategyExchanges } from '@/hooks/useStrategyExchanges'
import type { PythonStrategy } from '@/types/python-strategy'
import { CRYPTO_EXCHANGE_VALUE, SCHEDULE_DAYS } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { ALL_DAY_START, ALL_DAYS, RunAllDaySwitch } from './RunAllDaySwitch'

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
      <div className="container mx-auto py-6 max-w-2xl space-y-6">
        <Skeleton className="h-8 w-32" />
        <Skeleton className="h-12" />
        <Skeleton className="h-64" />
      </div>
    )
  }

  if (!strategy) {
    return null
  }

  if (strategy.status === 'running') {
    return (
      <div className="container mx-auto py-6 max-w-2xl space-y-6">
        <Button variant="ghost" asChild>
          <Link to="/python">
            <ArrowLeft className="h-4 w-4 mr-2" />
            Back to Python Strategies
          </Link>
        </Button>
        <Card>
          <CardContent className="pt-6">
            <p className="text-muted-foreground">
              Cannot modify schedule while strategy is running. Please stop the strategy first.
            </p>
          </CardContent>
        </Card>
      </div>
    )
  }

  return (
    <div className="container mx-auto py-6 max-w-2xl space-y-6">
      {/* Back Button */}
      <Button variant="ghost" asChild>
        <Link to="/python">
          <ArrowLeft className="h-4 w-4 mr-2" />
          Back to Python Strategies
        </Link>
      </Button>

      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Edit Schedule</h1>
        <p className="text-muted-foreground">{strategy.name}</p>
      </div>

      {/* Form */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Calendar className="h-5 w-5" />
            Schedule Settings
          </CardTitle>
          <CardDescription>
            Set when the strategy should automatically start and stop (IST)
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-6">
            {/* Exchange */}
            <div className="space-y-2">
              <Label htmlFor="exchange">Exchange</Label>
              <select
                id="exchange"
                value={exchange}
                onChange={(e) => {
                  setExchange(e.target.value)
                  // Moving a strategy to CRYPTO offers it the full day by default.
                  if (e.target.value === CRYPTO_EXCHANGE_VALUE) setRunAllDay(true)
                }}
                className="w-full px-3 py-2 text-sm border rounded-md bg-background focus:outline-none focus:ring-2 focus:ring-primary"
              >
                {exchanges.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <p className="text-xs text-muted-foreground">
                {isCrypto
                  ? 'CRYPTO trades 24/7. Run the strategy around the clock, or limit it to set hours.'
                  : 'Drives holiday awareness for this strategy. Each exchange has its own holiday list and per-date session timings (e.g. on 14-Apr-2026 NSE/BSE are closed but MCX runs 17:00-23:55 per the calendar DB). SPECIAL_SESSION entries also override weekend rejects (e.g. Sunday Muhurat).'}
              </p>
            </div>

            {isCrypto && <RunAllDaySwitch checked={runAllDay} onCheckedChange={setRunAllDay} />}

            {/* Times and days: a 24/7 strategy has neither. */}
            {!allDay && (
              <>
                <div className="space-y-2">
                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <Label htmlFor="start_time" className="flex items-center gap-2">
                        <Clock className="h-4 w-4" />
                        Start Time (IST)
                      </Label>
                      <Input
                        id="start_time"
                        type="time"
                        value={startTime}
                        onChange={(e) => setStartTime(e.target.value)}
                        required
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="stop_time" className="flex items-center gap-2">
                        <Clock className="h-4 w-4" />
                        Stop Time (IST)
                      </Label>
                      <Input
                        id="stop_time"
                        type="time"
                        value={stopTime}
                        onChange={(e) => setStopTime(e.target.value)}
                        required
                      />
                    </div>
                  </div>
                  {sessionWindow && !isCrypto && (
                    <p className="text-xs text-muted-foreground">
                      {exchange} trades {sessionWindow.start} - {sessionWindow.stop} IST today. The
                      strategy is stopped at whichever comes first, your stop time or the session
                      close.
                    </p>
                  )}
                </div>

                {/* Days Selection */}
                <div className="space-y-3">
                  <Label>Days to Run</Label>
                  <div className="flex flex-wrap gap-2">
                    {SCHEDULE_DAYS.map((day) => (
                      <button
                        type="button"
                        key={day.value}
                        className={`flex items-center gap-2 px-3 py-2 rounded-lg border cursor-pointer transition-colors ${
                          selectedDays.includes(day.value)
                            ? 'bg-primary text-primary-foreground border-primary'
                            : 'bg-background hover:bg-muted'
                        }`}
                        onClick={() => handleDayToggle(day.value)}
                      >
                        <div
                          className={`h-4 w-4 rounded border flex items-center justify-center ${
                            selectedDays.includes(day.value)
                              ? 'bg-primary-foreground border-primary-foreground'
                              : 'border-current'
                          }`}
                        >
                          {selectedDays.includes(day.value) && (
                            <svg
                              className="h-3 w-3 text-primary"
                              viewBox="0 0 24 24"
                              fill="none"
                              stroke="currentColor"
                              strokeWidth="3"
                            >
                              <polyline points="20 6 9 17 4 12" />
                            </svg>
                          )}
                        </div>
                        <span className="text-sm font-medium">{day.label}</span>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Quick Select */}
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setSelectedDays(['mon', 'tue', 'wed', 'thu', 'fri'])}
                  >
                    Weekdays
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setSelectedDays(['sat', 'sun'])}
                  >
                    Weekend
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      setSelectedDays(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'])
                    }
                  >
                    Every Day
                  </Button>
                </div>
              </>
            )}

            {/* Submit */}
            <div className="flex gap-3 pt-4">
              <Button
                type="button"
                variant="outline"
                className="flex-1"
                onClick={() => navigate('/python')}
              >
                Cancel
              </Button>
              <Button type="submit" className="flex-1" disabled={saving}>
                {saving ? 'Saving...' : 'Save Schedule'}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}

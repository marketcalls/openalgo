import type { Routine, RoutineRun, SchedulePreview } from '@/api/agent'

export function routineRun(values: Partial<RoutineRun> = {}): RoutineRun {
  return {
    id: 1,
    routine_id: 1,
    scheduled_for: '2026-12-07T03:50:00+00:00',
    status: 'started',
    manual: false,
    source: 'schedule',
    conversation_id: 40,
    outcome: null,
    times: 1,
    first_for: null,
    started_at: '2026-12-07T03:50:02+00:00',
    ai: true,
    output: null,
    errors: null,
    duration_ms: null,
    orders: [],
    report: 'posted',
    report_to: 12,
    finished_at: '2026-12-07T03:51:10+00:00',
    sent: {},
    created_at: '2026-12-07T03:50:02+00:00',
    ...values,
  }
}

/** Weekdays at 09:20 IST on trading days, on, with one AI run today. */
export function routine(id: number, values: Partial<Routine> = {}): Routine {
  return {
    id,
    bot_id: 7,
    name: 'Open check',
    task: 'Check my positions',
    trigger: 'schedule',
    event: null,
    has_address: false,
    schedule: {
      kind: 'daily',
      at: '09:20',
      days: '12345',
      every_minutes: 0,
      until: '',
      trading_days: true,
      cron: '',
      repeat: 0,
    },
    enabled: true,
    options: { web_search: true, trading_enabled: false },
    kind: 'ai',
    code: null,
    check: null,
    check_read_at: null,
    time_limit: null,
    code_approved: false,
    ai_runs_per_day: 24,
    ai_runs_today: 1,
    runs_left: null,
    failures: 0,
    delivery_error: null,
    delivery_failed_at: null,
    described: 'Weekdays at 09:20 IST, on trading days',
    next_at: '2026-12-08T03:50:00+00:00',
    next_runs: [
      '2026-12-08T03:50:00+00:00',
      '2026-12-09T03:50:00+00:00',
      '2026-12-10T03:50:00+00:00',
    ],
    done: false,
    waiting: false,
    runs_per_day: 1,
    reports_apart: false,
    queued: null,
    undo: null,
    last_run: routineRun(),
    created_at: '2026-12-01T00:00:00+00:00',
    updated_at: '2026-12-01T00:00:00+00:00',
    ...values,
  }
}

export const WEEKDAYS_PREVIEW: SchedulePreview = {
  schedule: routine(1).schedule as SchedulePreview['schedule'],
  described: 'Weekdays at 09:20 IST, on trading days',
  next: ['2026-12-08T03:50:00+00:00', '2026-12-09T03:50:00+00:00', '2026-12-10T03:50:00+00:00'],
  runs_per_day: 1,
}

export const EVERY_MARKET_MINUTE: SchedulePreview = {
  schedule: {
    kind: 'interval',
    at: '09:15',
    days: '1234567',
    every_minutes: 1,
    until: '15:30',
    trading_days: true,
    cron: '',
    repeat: 0,
  },
  described: 'Every minute from 09:15 to 15:30 IST, on trading days',
  next: ['2026-12-08T03:46:00+00:00', '2026-12-08T03:47:00+00:00', '2026-12-08T03:48:00+00:00'],
  runs_per_day: 376,
}

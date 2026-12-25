import { ChevronLeft, ChevronRight } from 'lucide-react'
import { type CSSProperties, type ReactNode, useState } from 'react'
import type { Routine, RoutineCalendarDay, RoutineScope } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import {
  addDays,
  dayLabel,
  dayName,
  hasNextWeek,
  hourSpan,
  istClock,
  istMinutes,
  lanes,
  MARKS_PER_DAY,
  mondayOf,
  rangeLabel,
} from '@/lib/agent/automations'
import { istToday, useRoutineCalendar } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'

const WEEK = 7
const HOUR_HEIGHT = 48
const MARK_HEIGHT = 20
const BAND_HEIGHT = 36
const TINTS = [
  'border-l-chart-1 bg-chart-1/10',
  'border-l-chart-2 bg-chart-2/10',
  'border-l-chart-3 bg-chart-3/10',
  'border-l-chart-4 bg-chart-4/10',
  'border-l-chart-5 bg-chart-5/10',
] as const
const SKIPPED = 'border-dashed border-l-muted-foreground/50 bg-muted/60 text-muted-foreground'

interface AutomationsCalendarProps {
  bot: RoutineScope
  routines: readonly Routine[]
  onOpen: (routine: Routine) => void
  now?: Date
}

/** A week of upcoming runs on the Indian clock: one column a day, one day at a time on a phone. */
export function AutomationsCalendar({
  bot,
  routines,
  onOpen,
  now = new Date(),
}: AutomationsCalendarProps) {
  const today = istToday(now)
  const thisWeek = mondayOf(today)
  const [start, setStart] = useState(thisWeek)
  const [picked, setPicked] = useState(today)
  const calendar = useRoutineCalendar(bot, start, WEEK)
  const dates = Array.from({ length: WEEK }, (_, index) => addDays(start, index))
  const shownDay = dates.includes(picked) ? picked : (dates[0] ?? start)
  const tints = new Map(routines.map((routine, index) => [routine.id, TINTS[index % TINTS.length]]))
  const byId = new Map(routines.map((routine) => [routine.id, routine]))
  const span = hourSpan(calendar.days)
  const hours = Array.from({ length: span.last - span.first }, (_, index) => span.first + index)
  const go = (weeks: number) => {
    const next = addDays(start, weeks * WEEK)
    setStart(next)
    setPicked(next === thisWeek ? today : next)
  }

  return (
    <section aria-label="Calendar" className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="Previous week"
          disabled={start <= thisWeek}
          onClick={() => go(-1)}
        >
          <ChevronLeft aria-hidden />
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={start === thisWeek}
          onClick={() => {
            setStart(thisWeek)
            setPicked(today)
          }}
        >
          This week
        </Button>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          aria-label="Next week"
          disabled={!hasNextWeek(start, today)}
          onClick={() => go(1)}
        >
          <ChevronRight aria-hidden />
        </Button>
        <h2 className="text-sm font-semibold text-foreground">
          {rangeLabel(start, addDays(start, WEEK - 1))}
        </h2>
        <p className="ml-auto text-xs text-text-3">
          IST. Runs past an automation's daily AI limit show as skipped. Webhook and event
          automations run when called, so they are not shown.
        </p>
      </div>
      <fieldset className="m-0 grid grid-cols-7 gap-1 border-0 p-0 md:hidden">
        <legend className="sr-only">Day</legend>
        {dates.map((date) => {
          const { weekday, day } = dayLabel(date)
          return (
            <Button
              key={date}
              type="button"
              size="sm"
              variant={date === shownDay ? 'secondary' : 'ghost'}
              aria-pressed={date === shownDay}
              className="h-auto flex-col gap-0 px-0 py-1"
              onClick={() => setPicked(date)}
            >
              <span className="text-xs text-muted-foreground">{weekday}</span>
              <span className="tabular-nums">{day}</span>
            </Button>
          )
        })}
      </fieldset>
      {calendar.error ? (
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center gap-4">
            <span className="min-w-0 flex-1">{`${calendar.error}. Try again.`}</span>
            <Button type="button" size="sm" variant="outline" onClick={calendar.retry}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      ) : calendar.loading ? (
        <Skeleton className="h-96 w-full" />
      ) : (
        // A solid frame in every look; in Analyzer the rules inside it are dashed.
        <div className="overflow-hidden rounded-md border border-line bg-surface">
          <div className="hidden grid-cols-[48px_repeat(7,1fr)] border-b border-line [--tw-border-style:var(--rule-style)] md:grid">
            <span />
            {dates.map((date) => {
              const { weekday, day } = dayLabel(date)
              return (
                <div
                  key={date}
                  className={cn(
                    'border-l border-grid px-2 py-2 text-center [--tw-border-style:var(--rule-style)]',
                    date === today && 'bg-raised'
                  )}
                >
                  <span className="block text-xs text-muted-foreground">{weekday}</span>
                  <span
                    className={cn(
                      'font-mono text-sm tabular-nums',
                      date === today && 'font-semibold'
                    )}
                  >
                    {day}
                  </span>
                </div>
              )
            })}
          </div>
          <div className="max-h-[60dvh] overflow-y-auto">
            <div
              className="relative grid grid-cols-[48px_1fr] md:grid-cols-[48px_repeat(7,1fr)]"
              style={{ height: hours.length * HOUR_HEIGHT }}
            >
              <div className="relative">
                {hours.map((hour, index) => (
                  <span
                    key={hour}
                    className="absolute right-2 font-mono text-xs text-text-3 tabular-nums"
                    style={{ top: index * HOUR_HEIGHT }}
                  >
                    {`${String(hour).padStart(2, '0')}:00`}
                  </span>
                ))}
              </div>
              {dates.map((date) => (
                <DayColumn
                  key={date}
                  hidden={date !== shownDay}
                  firstHour={span.first}
                  hours={hours.length}
                  nowMinutes={date === today ? istMinutes(now.toISOString()) : null}
                  days={calendar.days.filter((day) => day.date === date)}
                  byId={byId}
                  tints={tints}
                  onOpen={onOpen}
                />
              ))}
            </div>
          </div>
        </div>
      )}
      {!calendar.loading && !calendar.error && calendar.days.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing is scheduled this week.</p>
      ) : null}
    </section>
  )
}

interface DayColumnProps {
  hidden: boolean
  firstHour: number
  hours: number
  nowMinutes: number | null
  days: RoutineCalendarDay[]
  byId: Map<number, Routine>
  tints: Map<number, string | undefined>
  onOpen: (routine: Routine) => void
}

function DayColumn({
  hidden,
  firstHour,
  hours,
  nowMinutes,
  days,
  byId,
  tints,
  onOpen,
}: DayColumnProps) {
  const top = (minutes: number) => ((minutes - firstHour * 60) / 60) * HOUR_HEIGHT
  const shownNow = nowMinutes !== null && nowMinutes >= firstHour * 60
  return (
    <div
      className={cn(
        'relative border-l border-grid [--tw-border-style:var(--rule-style)]',
        hidden && 'hidden md:block'
      )}
    >
      {Array.from({ length: hours }, (_, index) => (
        <div
          key={`line-${firstHour + index}`}
          aria-hidden
          className="absolute inset-x-0 border-t border-dashed border-grid"
          style={{ top: index * HOUR_HEIGHT }}
        />
      ))}
      {shownNow ? (
        <div
          aria-hidden
          className="absolute inset-x-0 z-10 border-t-2 border-brand"
          style={{ top: top(nowMinutes) }}
        />
      ) : null}
      {lanes(days).map(({ day, lane, lanes: count }) => {
        const routine = byId.get(day.routine_id)
        if (!routine) return null
        return (
          <RoutineMarks
            key={day.routine_id}
            day={day}
            routine={routine}
            tint={tints.get(routine.id)}
            place={{ left: `${(lane / count) * 100}%`, width: `${100 / count}%` }}
            top={top}
            onOpen={() => onOpen(routine)}
          />
        )
      })}
    </div>
  )
}

interface RoutineMarksProps {
  day: RoutineCalendarDay
  routine: Routine
  tint: string | undefined
  place: CSSProperties
  top: (minutes: number) => number
  onOpen: () => void
}

/** One routine's day: a mark per run, or one band for a busy day, then its runs past the limit. */
function RoutineMarks({ day, routine, tint, place, top, onOpen }: RoutineMarksProps) {
  const span = (from: string, until: string, least: number, below = 0) => {
    const at = Math.max(top(istMinutes(from)), below)
    return { ...place, top: at, height: Math.max(top(istMinutes(until)) - at, least) }
  }
  const when = `${routine.name}, ${dayName(day.date)}`
  const first = day.times[0]
  const banded = day.last !== null && first !== undefined && day.count > MARKS_PER_DAY
  const band = banded ? span(first, day.last ?? first, BAND_HEIGHT) : null
  const lastMark = day.times.at(-1)
  const drawnUntil = band
    ? band.top + band.height
    : lastMark
      ? top(istMinutes(lastMark)) + MARK_HEIGHT
      : 0
  return (
    <>
      {band && first !== undefined && day.last !== null ? (
        <Mark
          label={`${when}, ${day.count} runs from ${istClock(first)} to ${istClock(day.last)}`}
          tint={tint}
          onClick={onOpen}
          style={band}
        >
          <span className="block truncate font-medium">{routine.name}</span>
          <span className="block truncate text-muted-foreground tabular-nums">
            {`${day.count} runs, ${istClock(first)} to ${istClock(day.last)}`}
          </span>
        </Mark>
      ) : (
        day.times.map((time) => (
          <Mark
            key={time}
            label={`${when}, ${istClock(time)}`}
            tint={tint}
            onClick={onOpen}
            style={{ ...place, top: top(istMinutes(time)), height: MARK_HEIGHT }}
          >
            <span className="block truncate">
              <span className="tabular-nums">{istClock(time)}</span> {routine.name}
            </span>
          </Mark>
        ))
      )}
      {day.skipped_from !== null && day.skipped_until !== null ? (
        <Mark
          label={skippedLabel(when, day.skipped, day.skipped_from, day.skipped_until)}
          tint={SKIPPED}
          onClick={onOpen}
          style={span(day.skipped_from, day.skipped_until, BAND_HEIGHT, drawnUntil + 2)}
        >
          <span className="block truncate">{routine.name}</span>
          <span className="block truncate tabular-nums">
            {day.skipped === 1
              ? `${istClock(day.skipped_from)} skipped`
              : `${day.skipped} skipped, ${istClock(day.skipped_from)} to ${istClock(day.skipped_until)}`}
          </span>
        </Mark>
      ) : null}
    </>
  )
}

function skippedLabel(when: string, skipped: number, from: string, until: string): string {
  const times =
    skipped === 1 ? istClock(from) : `${skipped} runs from ${istClock(from)} to ${istClock(until)}`
  return `${when}, ${times}, skipped: past its daily limit on AI runs`
}

function Mark({
  label,
  tint,
  style,
  onClick,
  children,
}: {
  label: string
  tint: string | undefined
  style: CSSProperties
  onClick: () => void
  children: ReactNode
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      aria-label={label}
      title={label}
      onClick={onClick}
      style={style}
      className={cn(
        'absolute z-20 h-auto flex-col items-stretch justify-start gap-0 overflow-hidden rounded-sm border-l-2 px-1 py-0 text-left text-xs font-normal whitespace-normal',
        tint
      )}
    >
      {children}
    </Button>
  )
}

import { RotateCcw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { RULE } from './tags'

interface SliderRowProps {
  label: string
  accessibleLabel: string
  sublabel: string
  value: number
  min: number
  max: number
  step: number
  formatter: (v: number) => string
  onChange: (v: number) => void
  disabled?: boolean
  centered?: boolean
}

function SliderRow({
  label,
  accessibleLabel,
  sublabel,
  value,
  min,
  max,
  step,
  formatter,
  onChange,
  disabled = false,
  centered = false,
}: SliderRowProps) {
  // The native range keeps the browser's thumb, which stays visible in every
  // look; accent-color tints its track and thumb with the theme's accent.
  return (
    <div
      className={cn(
        'min-w-0 border-b px-4 py-2.5 last:border-b-0 md:border-r md:border-b-0 md:last:border-r-0',
        RULE
      )}
    >
      <div className="flex items-baseline gap-2">
        <div className="min-w-0 flex-1 max-md:flex max-md:items-baseline max-md:gap-2">
          <div className="text-sm leading-5 font-medium text-foreground">{label}</div>
          <div className="truncate text-xs text-text-3">{sublabel}</div>
        </div>
        <span className="shrink-0 font-mono text-sm text-foreground tabular-nums">
          {formatter(value)}
        </span>
      </div>
      <div className="relative mt-1">
        <input
          type="range"
          aria-label={accessibleLabel}
          aria-valuetext={formatter(value)}
          min={min}
          max={max}
          step={step}
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(Number(e.target.value))}
          className={cn(
            'h-5 w-full cursor-pointer accent-brand outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:h-11',
            disabled && 'cursor-not-allowed opacity-50'
          )}
        />
        <div className="flex justify-between font-mono text-[11px] leading-4 text-text-3 tabular-nums">
          <span>{formatter(min)}</span>
          {centered && <span>0</span>}
          <span>{formatter(max)}</span>
        </div>
      </div>
    </div>
  )
}

export interface SimulatorsProps {
  spotShiftPct: number
  ivShiftPct: number
  daysElapsed: number
  maxDays: number
  onSpotShiftChange: (v: number) => void
  onIvShiftChange: (v: number) => void
  onDaysElapsedChange: (v: number) => void
  onReset: () => void
}

export function Simulators({
  spotShiftPct,
  ivShiftPct,
  daysElapsed,
  maxDays,
  onSpotShiftChange,
  onIvShiftChange,
  onDaysElapsedChange,
  onReset,
}: SimulatorsProps) {
  const maxShiftedDays = Math.max(0, maxDays)
  const hasTimeRemaining = maxShiftedDays > 0
  const isSubDay = maxShiftedDays < 1
  const maxHourlyStep = 1 / 24
  const timePartitions =
    isSubDay && maxShiftedDays > 0 ? Math.ceil(maxShiftedDays / maxHourlyStep) : 0
  const timeSliderValue =
    isSubDay && timePartitions > 0
      ? Math.round((Math.min(daysElapsed, maxShiftedDays) / maxShiftedDays) * timePartitions)
      : daysElapsed
  const timeSliderMax = isSubDay ? timePartitions : maxShiftedDays
  const timeStep = isSubDay ? 1 : 0.25
  const sliderValueToDays = (value: number) => {
    if (!isSubDay || timePartitions === 0) return isSubDay ? 0 : value
    if (value >= timePartitions) return maxShiftedDays
    return (value * maxShiftedDays) / timePartitions
  }
  const formatTime = (value: number) => {
    const totalSeconds = Math.max(0, Math.round(value * 24 * 60 * 60))
    const totalHours = Math.round((totalSeconds / (60 * 60)) * 10) / 10
    if (isSubDay) {
      if (totalSeconds < 60) return `+${totalSeconds}s`
      if (totalSeconds < 60 * 60) {
        const minutes = Math.floor(totalSeconds / 60)
        const seconds = totalSeconds % 60
        return seconds === 0 ? `+${minutes}m` : `+${minutes}m ${seconds}s`
      }
      return `+${totalHours.toLocaleString()}h`
    }
    const wholeDays = Math.floor(totalHours / 24)
    const hours = Math.round((totalHours - wholeDays * 24) * 10) / 10
    if (hours === 0) return `+${wholeDays}d`
    if (wholeDays === 0) return `+${hours.toLocaleString()}h`
    return `+${wholeDays}d ${hours.toLocaleString()}h`
  }
  const isDirty = spotShiftPct !== 0 || ivShiftPct !== 0 || daysElapsed !== 0

  return (
    <div className="min-w-0 bg-surface">
      <div className="flex min-h-10 items-center justify-between gap-3 px-4 py-1.5">
        <div className="flex min-w-0 flex-col md:flex-row md:items-baseline md:gap-2">
          <h3 className="shrink-0 text-sm leading-5 font-semibold text-foreground">
            What-If Simulator
          </h3>
          <p className="truncate text-xs text-text-3">
            Stress-test the strategy across spot, IV and time
          </p>
        </div>
        <Button
          variant="ghost"
          size="xs"
          onClick={onReset}
          disabled={!isDirty}
          className="max-md:h-11"
        >
          <RotateCcw className="size-3.5" />
          Reset
        </Button>
      </div>
      <div className={cn('grid grid-cols-1 border-t md:grid-cols-3', RULE)}>
        <SliderRow
          label="Spot Price"
          accessibleLabel="Spot price shift"
          sublabel="Move underlying up or down"
          value={spotShiftPct}
          min={-10}
          max={10}
          step={0.1}
          centered
          formatter={(v) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`}
          onChange={onSpotShiftChange}
        />
        <SliderRow
          label="Implied Volatility"
          accessibleLabel="Implied volatility shift"
          sublabel="Vol expansion or crush"
          value={ivShiftPct}
          min={-50}
          max={50}
          step={1}
          centered
          formatter={(v) => `${v > 0 ? '+' : ''}${v.toFixed(0)}%`}
          onChange={onIvShiftChange}
        />
        <SliderRow
          label={isSubDay ? 'Hours Forward' : 'Days Forward'}
          accessibleLabel="Time forward"
          sublabel="Advance time toward expiry"
          value={timeSliderValue}
          min={0}
          max={timeSliderMax}
          step={timeStep}
          disabled={!hasTimeRemaining}
          formatter={(value) => formatTime(sliderValueToDays(value))}
          onChange={(value) => onDaysElapsedChange(sliderValueToDays(value))}
        />
      </div>
    </div>
  )
}

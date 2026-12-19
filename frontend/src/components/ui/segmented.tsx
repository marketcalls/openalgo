import { cva } from 'class-variance-authority'
import * as React from 'react'

import { cn } from '@/lib/utils'

interface SegmentedOption {
  value: string
  label: React.ReactNode
  disabled?: boolean
}

interface SegmentedProps
  extends Omit<React.ComponentProps<'div'>, 'children' | 'defaultValue' | 'onChange' | 'role'> {
  value: string
  onValueChange: (value: string) => void
  options: SegmentedOption[]
}

/**
 * A segmented track: the segments on a raised ground, 2px in from its edge.
 * The caller sets its display, width and height.
 */
const segmentTrack = 'items-stretch rounded-md bg-raised p-0.5'

/**
 * One segment of a track, in text 2 until chosen, when it lifts onto the
 * surface. A 1px border on every segment, transparent until chosen, so the
 * lift adds no width. The caller sets its padding, focus ring and width.
 */
const segmentVariants = cva(
  'inline-flex items-center justify-center rounded-sm border border-transparent text-xs font-medium text-text-2 transition-colors hover:text-foreground',
  {
    variants: {
      chosen: {
        true: 'border-line bg-surface text-foreground',
        false: '',
      },
    },
    defaultVariants: {
      chosen: false,
    },
  }
)

const NEXT_KEYS = new Set(['ArrowRight', 'ArrowDown'])
const PREVIOUS_KEYS = new Set(['ArrowLeft', 'ArrowUp'])

/**
 * One choice from a short fixed set, drawn as a row of segments.
 *
 * It is a radio group to assistive technology: one segment is a tab stop, the
 * arrow keys move to the next enabled segment and choose it, as native radios
 * do, and Home and End jump to the first and last enabled segment.
 */
function Segmented({ value, onValueChange, options, className, ...props }: SegmentedProps) {
  const segments = React.useRef<(HTMLButtonElement | null)[]>([])
  const enabled = options.flatMap((option, index) => (option.disabled ? [] : [index]))
  const selected = options.findIndex((option) => option.value === value)
  // With no enabled selection the first enabled segment takes the tab stop, or Tab skips the group.
  const tabStop = enabled.includes(selected) ? selected : (enabled[0] ?? -1)

  const choose = (index: number) => {
    segments.current[index]?.focus()
    if (options[index].value !== value) onValueChange(options[index].value)
  }

  const moveFrom = (index: number, event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (enabled.length === 0) return
    const at = enabled.indexOf(index)
    let target: number | undefined
    if (NEXT_KEYS.has(event.key)) target = enabled[(at + 1) % enabled.length]
    else if (PREVIOUS_KEYS.has(event.key))
      target = enabled[(at - 1 + enabled.length) % enabled.length]
    else if (event.key === 'Home') target = enabled[0]
    else if (event.key === 'End') target = enabled[enabled.length - 1]
    if (target === undefined) return
    // The arrows would otherwise scroll the page as well as move the choice.
    event.preventDefault()
    choose(target)
  }

  return (
    <div
      {...props}
      role="radiogroup"
      data-slot="segmented"
      className={cn(
        'inline-flex h-8 shrink-0',
        segmentTrack,
        // The ring circles the whole track, not the one segment holding focus.
        'has-[:focus-visible]:outline-solid has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring',
        className
      )}
    >
      {options.map((option, index) => {
        const isSelected = index === selected
        return (
          // biome-ignore lint/a11y/useSemanticElements: a native radio has no Home and End and cannot be the drawn segment itself; the button carries the radio role, aria-checked and the roving tab stop instead.
          <button
            key={option.value}
            ref={(segment) => {
              segments.current[index] = segment
            }}
            type="button"
            role="radio"
            aria-checked={isSelected}
            data-slot="segmented-item"
            data-state={isSelected ? 'checked' : 'unchecked'}
            disabled={option.disabled}
            tabIndex={index === tabStop ? 0 : -1}
            onClick={() => choose(index)}
            onKeyDown={(event) => moveFrom(index, event)}
            className={cn(
              segmentVariants({ chosen: isSelected }),
              'px-[11px] whitespace-nowrap outline-none disabled:pointer-events-none disabled:opacity-50'
            )}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}

export { Segmented, type SegmentedOption, type SegmentedProps, segmentTrack, segmentVariants }

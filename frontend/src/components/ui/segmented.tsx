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
  /** 28 for terminal bands and dense forms, 32 elsewhere. */
  size?: 'sm' | 'default'
  /** Mono labels, for options that are codes such as MIS, CNC, NRML. */
  mono?: boolean
}

const NEXT_KEYS = new Set(['ArrowRight', 'ArrowDown'])
const PREVIOUS_KEYS = new Set(['ArrowLeft', 'ArrowUp'])

/**
 * One choice from a short fixed set, drawn as a row of segments.
 *
 * It is a radio group to assistive technology: one segment is a tab stop, the
 * arrow keys move to the next enabled segment and choose it, as native radios
 * do, and Home and End jump to the first and last enabled segment.
 */
function Segmented({
  value,
  onValueChange,
  options,
  size = 'default',
  mono = false,
  className,
  ...props
}: SegmentedProps) {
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
      data-size={size}
      className={cn(
        // The ring circles the whole track, not the one segment holding focus.
        'inline-flex shrink-0 items-stretch rounded-md bg-raised p-0.5 has-[:focus-visible]:outline-solid has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring',
        size === 'sm' ? 'h-7' : 'h-8',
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
              // A 1px border on every segment, transparent until chosen, so the lift adds no width.
              'inline-flex items-center justify-center rounded-sm border border-transparent text-xs font-medium whitespace-nowrap text-text-2 transition-colors outline-none hover:text-foreground disabled:pointer-events-none disabled:opacity-50 data-[state=checked]:border-line data-[state=checked]:bg-surface data-[state=checked]:text-foreground',
              size === 'sm' ? 'px-[7px]' : 'px-[11px]',
              mono && 'font-mono'
            )}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}

export { Segmented, type SegmentedOption, type SegmentedProps }

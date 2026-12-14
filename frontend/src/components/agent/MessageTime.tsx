import { type PointerEvent, useEffect, useRef, useState } from 'react'
import { exactTime, stampLabel } from '@/lib/agent/timeStamps'
import { cn } from '@/lib/utils'

/** How long a finger rests on a message before its exact time shows. */
export const LONG_PRESS_MS = 500
const SHOWN_MS = 4000

interface ExactTimeProps {
  title: string | undefined
  onPointerDown: (event: PointerEvent) => void
  onPointerUp: () => void
  onPointerLeave: () => void
  onPointerCancel: () => void
}

/**
 * A message's exact time: its title on hover, and a line under it for a few
 * seconds after a long press on a touch screen.
 */
export function useExactTime(at: number | null): { props: ExactTimeProps; shown: string | null } {
  const [pressed, setPressed] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const exact = at === null ? null : exactTime(at)

  const release = () => {
    if (timer.current !== null) clearTimeout(timer.current)
    timer.current = null
  }

  useEffect(() => {
    if (!pressed) return
    const hide = setTimeout(() => setPressed(false), SHOWN_MS)
    return () => clearTimeout(hide)
  }, [pressed])

  useEffect(() => {
    const pending = timer
    return () => {
      if (pending.current !== null) clearTimeout(pending.current)
    }
  }, [])

  return {
    props: {
      title: exact ?? undefined,
      onPointerDown: (event) => {
        if (exact === null || event.pointerType !== 'touch') return
        release()
        timer.current = setTimeout(() => setPressed(true), LONG_PRESS_MS)
      },
      onPointerUp: release,
      onPointerLeave: release,
      onPointerCancel: release,
    },
    shown: pressed ? exact : null,
  }
}

/** The exact time a long press asked for, under the message. */
export function ExactTimeLine({ text, className }: { text: string | null; className?: string }) {
  if (text === null) return null
  return (
    <p className={cn('text-[11px] text-muted-foreground', className)} data-testid="exact-time">
      {text}
    </p>
  )
}

/** The time line a thread shows above a message: `Today 3:19 PM`. */
export function TimeStampLine({ at }: { at: number }) {
  return (
    <p
      className="py-1 text-center text-[11px] font-medium text-muted-foreground"
      data-testid="time-stamp"
      title={exactTime(at)}
    >
      {stampLabel(at)}
    </p>
  )
}

import type * as React from 'react'
import { useEffect, useState } from 'react'

import { cn } from '@/lib/utils'

const MESSAGE = 'Loading...'

/**
 * How long the status region sits empty before the message goes into it.
 *
 * Several screen readers announce a live region only when its content
 * changes, not when the region appears already holding text, so the region
 * mounts empty and is filled a moment later. A load that finishes sooner
 * announces nothing, which spares a quick page change from being talked over.
 */
export const ANNOUNCE_DELAY_MS = 100

type SpinnerProps = Omit<React.ComponentProps<'svg'>, 'children'> & {
  /** Rendered width and height in px. 16 replaces an icon in place; larger sizes are for whole regions. */
  size?: number
}

/**
 * A quarter arc over a faint ring, in the colour of the text around it.
 * Decorative: whoever shows it also says what is loading in words.
 */
export function Spinner({ size = 16, className, ...props }: SpinnerProps) {
  // The stroke is scaled against the 16-unit box so it renders at the icon weight (1.3px) at any size.
  const strokeWidth = Math.round((1.3 * 16 * 1000) / size) / 1000
  return (
    <svg
      data-slot="spinner"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      aria-hidden="true"
      className={cn('shrink-0 animate-spin', className)}
      {...props}
    >
      <circle cx="8" cy="8" r="6" opacity="0.25" />
      <path d="M8 2a6 6 0 0 1 6 6" />
    </svg>
  )
}

export function PageLoader() {
  const [announce, setAnnounce] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setAnnounce(true), ANNOUNCE_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [])

  return (
    <div className="min-h-screen flex items-center justify-center bg-background">
      <div className="flex flex-col items-center gap-3">
        <Spinner size={24} className="text-text-2" />
        {/* What everyone sees, unchanged. Screen readers hear the status below. */}
        <p className="text-sm leading-5 text-text-2" aria-hidden="true">
          {MESSAGE}
        </p>
        {/* output is a polite status region by default, so no role is needed. */}
        <output className="sr-only">{announce ? MESSAGE : ''}</output>
      </div>
    </div>
  )
}

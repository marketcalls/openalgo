/**
 * The frame around a chart the dashboard library draws: its Chart and Table
 * switches, the loading card shown before the library's chunk arrives, and the
 * rows shown in place of a chart the library could not draw.
 */

import { Component, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

interface RowsBoundaryProps {
  rows: ReactNode
  children: ReactNode
}

/**
 * Shows the stored rows in place of a view the library threw on, or whose
 * chunk failed to load (a tab left open across an upgrade asks for a chunk
 * the server no longer has), so a data view never takes the page down.
 */
export class RowsBoundary extends Component<RowsBoundaryProps, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: unknown) {
    console.error('[agent viz] data view', error)
  }

  render() {
    return this.state.failed ? this.props.rows : this.props.children
  }
}

/**
 * The library's loading card, drawn before its chunk arrives: a short line and
 * a block under a slow shimmer that stops for reduced motion.
 */
export function CardSkeleton() {
  return (
    <output
      className="flex min-h-[200px] flex-col gap-3 rounded-2xl border border-border bg-card px-6 py-5"
      aria-label="Loading the chart"
      data-view-skeleton=""
    >
      <span className="data-view-skel block h-3 w-[38%] rounded-lg" />
      <span className="data-view-skel block min-h-6 flex-1 rounded-lg" />
    </output>
  )
}

export function Toggle({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean
  onClick: () => void
  children: string
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'rounded-md border border-border px-2 py-0.5 text-[11px]',
        pressed ? 'bg-muted font-medium text-foreground' : 'text-muted-foreground'
      )}
    >
      {children}
    </button>
  )
}

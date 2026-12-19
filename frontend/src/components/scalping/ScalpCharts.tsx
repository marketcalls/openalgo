import { lazy, Suspense } from 'react'
import { cn } from '@/lib/utils'
import { RULE } from './scalpLook'

// The charts draw with the openalgo-charts engine, and they are off until the
// trader turns them on, so the engine is only fetched when they are.
const ScalpChart = lazy(() => import('./ScalpChart').then((m) => ({ default: m.ScalpChart })))

// 220 on a phone, where the panes stack; a row of panes under the order deck
// on wider screens.
const PANE_H = 'h-[220px] md:h-[200px] xl:h-[252px]'

interface Pane {
  symbol: string
  exchange: string
  title: string
}

interface ScalpChartsProps {
  /** Below 768, where the panes stack with the underlying first. */
  phone: boolean
  interval: string
  /** One instrument (equity or futures), or the call, underlying and put of a pair. */
  panes: { single: Pane } | { call: Pane; underlying: Pane; put: Pane }
}

/**
 * The live charts row, on the order deck's column grid with hairlines between
 * the panes. On a phone the panes stack with the underlying first, as its
 * quote rows do, and come in that order in the DOM so reading order follows
 * the screen. Keyed, a pane moves rather than remounts (and refetches) when
 * the width crosses 768.
 */
export function ScalpCharts({ phone, interval, panes }: ScalpChartsProps) {
  if ('single' in panes) {
    return (
      <Suspense fallback={<div className={cn('border-b bg-surface', PANE_H, RULE)} />}>
        <div className={cn('border-b', PANE_H, RULE)}>
          <ScalpChart {...panes.single} interval={interval} />
        </div>
      </Suspense>
    )
  }
  const call = (
    <div key="call" className={cn(PANE_H, 'max-md:border-b md:border-r', RULE)}>
      <ScalpChart {...panes.call} interval={interval} />
    </div>
  )
  const underlying = (
    <div key="underlying" className={cn(PANE_H, 'max-md:border-b md:border-r', RULE)}>
      <ScalpChart {...panes.underlying} interval={interval} />
    </div>
  )
  const put = (
    <div key="put" className={PANE_H}>
      <ScalpChart {...panes.put} interval={interval} />
    </div>
  )
  return (
    <Suspense fallback={<div className={cn('border-b bg-surface', PANE_H, RULE)} />}>
      <div className={cn('grid grid-cols-1 border-b md:grid-cols-3', RULE)}>
        {phone ? [underlying, call, put] : [call, underlying, put]}
      </div>
    </Suspense>
  )
}

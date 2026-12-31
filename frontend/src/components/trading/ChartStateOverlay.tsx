/**
 * The card a pane shows over its chart while the chart is not simply showing
 * bars: dots for a slow load, a no data card, or a failed load with Try again
 * and Dismiss.
 *
 * It never covers the chart with a scrim. A failed load leaves the previous
 * chart where it was, readable and usable around the card, and Dismiss takes
 * the card away. Only the card itself takes the pointer, and the loading
 * dots take nothing.
 */
import { buttonVariants } from '@/components/ui/button'
import { type ChartStateView, chartStateCopy } from '@/lib/trading/chartState'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

interface Props {
  view: ChartStateView | null
  onRetry(): void
  onDismiss(): void
}

export function ChartStateOverlay({ view, onRetry, onDismiss }: Props) {
  if (!view || view.kind === 'ready') return null
  const copy = chartStateCopy(view)
  const loading = view.kind === 'loading'
  return (
    <div
      className="pointer-events-none absolute inset-0 z-[15] flex items-center justify-center p-3"
      data-chart-state={view.kind}
    >
      <div
        role={copy.role}
        aria-live={copy.role === 'alert' ? 'assertive' : 'polite'}
        className={cn(
          'max-w-[min(22rem,100%)] rounded-lg border border-line bg-overlay text-center text-foreground shadow-overlay',
          loading ? 'px-4 py-3' : 'pointer-events-auto flex flex-col items-center gap-3 p-4'
        )}
      >
        {loading ? (
          <div className="flex flex-col items-center gap-2">
            <span className="flex gap-1" aria-hidden="true">
              {[0, 1, 2].map((i) => (
                <span
                  key={i}
                  className="size-1.5 animate-bounce rounded-full bg-text-2 motion-reduce:animate-none"
                  style={{ animationDelay: `${i * 150}ms` }}
                />
              ))}
            </span>
            <span className="text-xs text-text-2">{copy.title}</span>
          </div>
        ) : (
          <>
            {/* A failed load in the loss tone; no data is a quiet notice. */}
            <ChromeIcon
              id={view.kind === 'error' ? 'error' : 'info'}
              size={16}
              className={view.kind === 'error' ? 'text-loss' : 'text-text-3'}
            />
            <div className="flex flex-col items-center gap-1">
              <p className="break-words text-sm font-medium text-foreground">{copy.title}</p>
              <p className="break-words text-xs leading-4 text-text-2">{copy.text}</p>
            </div>
            <div className="flex justify-center gap-2 pt-1">
              <button
                type="button"
                className={cn(buttonVariants({ variant: 'outline', size: 'sm' }))}
                onClick={onRetry}
              >
                Try again
              </button>
              <button
                type="button"
                className={cn(buttonVariants({ variant: 'ghost', size: 'sm' }))}
                onClick={onDismiss}
              >
                Dismiss
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

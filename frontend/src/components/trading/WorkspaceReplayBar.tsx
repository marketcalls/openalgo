import type { CSSProperties } from 'react'
import { useEffect, useEffectEvent, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { formatBarStamp } from '@/lib/trading/replayClock'
import type { WorkspaceReplaySnapshot } from '@/lib/trading/workspaceReplay'
import { cn } from '@/lib/utils'
import { FRAMED_SELECT, SelectFrame } from './shell/SelectFrame'

/** The start bar under the pointer while one is chosen, read without a page render. */
export interface ReplayPickSource {
  subscribe(listener: () => void): () => void
  /** The hovered bar's own time, UTC seconds, or null. */
  time(): number | null
}

const NO_PICK: ReplayPickSource = { subscribe: () => () => {}, time: () => null }

/**
 * A native select drawn as the app's 28px select trigger, inside a
 * SelectFrame that draws the chevron; the frame carries the width.
 */
const SELECT = cn(
  'h-7 rounded-md border border-edge bg-raised pl-2 text-xs text-foreground outline-none focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50',
  FRAMED_SELECT
)

/**
 * The replay position as a hairline track: the played part in the accent, a
 * knob on the surface. `--fill` is the played share, set beside the value.
 */
const RANGE = cn(
  'h-4 w-28 shrink-0 cursor-pointer appearance-none rounded-full bg-transparent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 sm:w-40',
  '[&::-webkit-slider-runnable-track]:h-1 [&::-webkit-slider-runnable-track]:rounded-full [&::-webkit-slider-runnable-track]:bg-[linear-gradient(to_right,var(--brand)_var(--fill),var(--line-strong)_var(--fill))]',
  '[&::-webkit-slider-thumb]:-mt-[5px] [&::-webkit-slider-thumb]:size-3.5 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:border [&::-webkit-slider-thumb]:border-edge [&::-webkit-slider-thumb]:bg-surface',
  '[&::-moz-range-track]:h-1 [&::-moz-range-track]:rounded-full [&::-moz-range-track]:bg-line-strong [&::-moz-range-progress]:h-1 [&::-moz-range-progress]:rounded-full [&::-moz-range-progress]:bg-brand',
  '[&::-moz-range-thumb]:size-3.5 [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border [&::-moz-range-thumb]:border-edge [&::-moz-range-thumb]:bg-surface'
)

interface Props {
  snapshot: WorkspaceReplaySnapshot
  ownerLabel?: string
  error?: string | null
  onScopeChange(scope: 'focused' | 'all'): void
  onPlay(speed?: number): void
  onPause(): void
  onStep(): void
  onStepBack(): void
  onSeek(index: number): void
  onStop(): void
  confirmExit?: boolean
  onCancelExit?(): void
  onConfirmExit?(): void
  /** The owner chart's start bar while one is chosen. */
  pick?: ReplayPickSource
  /** The owner chart's interval, which decides whether the clock shows a time of day. */
  interval?: string
}

export function WorkspaceReplayBar({
  snapshot,
  ownerLabel = 'the selected chart',
  error,
  onScopeChange,
  onPlay,
  onPause,
  onStep,
  onStepBack,
  onSeek,
  onStop,
  confirmExit = false,
  onCancelExit,
  onConfirmExit,
  pick = NO_PICK,
  interval = '',
}: Props) {
  const [fullscreen, setFullscreen] = useState<Element | null>(null)
  useEffect(() => {
    const update = () => setFullscreen(document.fullscreenElement)
    update()
    document.addEventListener('fullscreenchange', update)
    return () => document.removeEventListener('fullscreenchange', update)
  }, [])
  const { phase, scope, state } = snapshot
  const choosing = phase === 'picking' || phase === 'loading'
  const pickedTime = useSyncExternalStore(pick.subscribe, pick.time, pick.time)
  /**
   * Escape cancels choosing a start bar, the way it puts a drawing tool down.
   * The section says it is open while choosing, so the page's own Escape
   * leaves the side panel alone for this press.
   */
  // The listener calls the latest onStop without being added again whenever
  // the parent passes a new one.
  const stopChoosing = useEffectEvent(onStop)
  useEffect(() => {
    if (!choosing) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      const target = event.target as HTMLElement | null
      if (target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)))
        return
      event.preventDefault()
      stopChoosing()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [choosing])
  if (phase === 'idle' && !error) return null
  const focused = state?.members.find((member) => member.id === state.focusedId)?.state
  const clock = formatBarStamp(focused?.bar?.time ?? null, interval)
  const picked = phase === 'picking' ? formatBarStamp(pickedTime, interval) : ''
  const played =
    state && state.total > 0
      ? `${Math.round(((state.index + 1) / state.total) * 1000) / 10}%`
      : '0%'
  const content = (
    <section
      className={cn(
        'absolute bottom-3 left-1/2 z-30 flex w-max max-w-[calc(100%_-_1.5rem)] -translate-x-1/2 flex-col gap-1 rounded-lg border border-line bg-overlay text-foreground shadow-overlay',
        choosing ? 'py-1 pr-1 pl-3' : 'p-1'
      )}
      aria-label="Workspace replay"
      data-trading-dialog-open={choosing ? 'true' : undefined}
    >
      {error && (
        <p role="alert" className={cn('text-xs text-loss', choosing ? 'pt-1' : 'px-2 pt-1')}>
          {error}
        </p>
      )}
      {phase !== 'idle' && (
        <div className="flex min-h-7 flex-wrap items-center justify-center gap-x-2 gap-y-1 text-xs leading-4">
          <span
            className={cn(
              'max-w-full font-medium break-words text-foreground',
              !choosing && 'pl-2'
            )}
          >
            Replay: <span className="font-mono">{ownerLabel}</span>
          </span>
          <SelectFrame className="w-34 shrink-0">
            <select
              aria-label="Replay scope"
              disabled={phase === 'loading'}
              value={scope}
              className={SELECT}
              onChange={(event) => onScopeChange(event.target.value as 'focused' | 'all')}
            >
              <option value="focused">Selected chart</option>
              <option value="all">All charts</option>
            </select>
          </SelectFrame>
          {(phase === 'picking' || phase === 'loading') && (
            <output className="text-foreground">
              {phase === 'loading' ? 'Loading replay history' : `Select a bar on ${ownerLabel}`}
            </output>
          )}
          {picked && (
            <span className="font-mono text-text-3 tabular-nums" data-replay-picked>
              Start: {picked}
            </span>
          )}
          {phase === 'active' && state && (
            <>
              <span className="flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="px-2"
                  aria-label="Previous observation"
                  disabled={state.index < 0}
                  onClick={onStepBack}
                >
                  <ChromeIcon id="step-back" size={16} />
                  Prev
                </Button>
                <Button
                  type="button"
                  size="sm"
                  className="px-2"
                  disabled={state.total === 0}
                  onClick={() => (state.playing ? onPause() : onPlay())}
                >
                  <ChromeIcon id={state.playing ? 'pause' : 'play'} size={16} />
                  {state.playing ? 'Pause' : 'Play'}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="px-2"
                  aria-label="Next observation"
                  disabled={state.index >= state.total - 1}
                  onClick={onStep}
                >
                  <ChromeIcon id="step-forward" size={16} />
                  Next
                </Button>
              </span>
              <input
                type="range"
                aria-label="Replay position"
                min={-1}
                max={Math.max(-1, state.total - 1)}
                value={state.index}
                disabled={state.total === 0}
                onChange={(event) => onSeek(Number(event.target.value))}
                className={RANGE}
                style={{ '--fill': played } as CSSProperties}
              />
              <span className="font-mono whitespace-nowrap text-text-2 tabular-nums">
                {state.index + 1} / {state.total}
              </span>
              {/* Only while a bar forms over several steps, so a whole-bar
                  replay does not carry a permanent 1/1. */}
              {focused && focused.subSteps > 1 && (
                <span
                  className="font-mono font-medium text-brand tabular-nums"
                  title="Step of the forming bar"
                  data-replay-substep
                >
                  {focused.subIndex + 1}/{focused.subSteps}
                </span>
              )}
              {/* A simulated step's prices were never traded; a trader testing
                  a stop against them has to know. */}
              {focused?.simulated && (
                <span
                  className="inline-flex h-5 items-center rounded-sm border border-warning/40 px-1.5 text-xs leading-4 font-medium whitespace-nowrap text-warning"
                  title="No finer bars for this candle: it forms along a path through its own open, high, low and close, and closes on the real candle"
                >
                  Simulated
                </span>
              )}
              {clock && (
                <span
                  className="font-mono font-medium whitespace-nowrap text-foreground tabular-nums"
                  data-replay-clock
                >
                  {clock}
                </span>
              )}
              <SelectFrame className="w-[68px] shrink-0">
                <select
                  aria-label="Replay speed"
                  value={state.speed}
                  onChange={(event) => onPlay(Number(event.target.value))}
                  className={cn(SELECT, 'font-mono')}
                >
                  {[0.5, 1, 2, 4, 10].map((speed) => (
                    <option key={speed} value={speed}>
                      {speed}x
                    </option>
                  ))}
                </select>
              </SelectFrame>
            </>
          )}
          <Button
            type="button"
            variant={phase === 'active' ? 'ghost' : 'outline'}
            size="sm"
            aria-label={phase === 'active' ? 'Stop replay' : 'Cancel replay'}
            onClick={onStop}
          >
            {phase === 'active' ? 'Exit' : 'Cancel'}
          </Button>
        </div>
      )}
      <Dialog
        open={confirmExit && phase === 'active'}
        onOpenChange={(open) => {
          if (!open) onCancelExit?.()
        }}
      >
        <DialogContent
          container={fullscreen instanceof HTMLElement ? fullscreen : null}
          className="sm:max-w-sm"
        >
          <DialogTitle>Leave replay?</DialogTitle>
          <DialogDescription>
            The charts return to their live sessions and the playhead is lost.
          </DialogDescription>
          <div className="flex justify-end gap-2 max-sm:flex-col-reverse max-sm:items-stretch">
            <Button type="button" variant="outline" onClick={onCancelExit}>
              Stay
            </Button>
            <Button type="button" onClick={onConfirmExit}>
              Leave
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </section>
  )
  return fullscreen ? createPortal(content, fullscreen) : content
}

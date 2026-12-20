/**
 * Choose what a chart's CSV download holds: every loaded bar or only those on
 * screen, which studies, and whether the comparison closes come along.
 *
 * Drawn over the chart it belongs to, like the pane's other short forms, and
 * gone the moment the file is written. Everything starts ticked, so pressing
 * Download at once writes exactly the file the menu wrote before there was a
 * choice.
 */
import { useEffect, useId, useState } from 'react'
import { Button } from '@/components/ui/button'
import type { DataExportOptions } from '@/lib/trading/chartDataExport'
import { cn } from '@/lib/utils'
import {
  FOOTER,
  MICRO,
  PANEL,
  RADIO,
  SCRIM,
  TITLE,
  TOUCH,
  TOUCH_BUTTON,
} from './dialogs/dialogLook'
import { TickBox } from './TickBox'

interface Props {
  /** What the file is of, such as `NIFTY 5m`. */
  source: string
  studies: readonly { id: string; name: string }[]
  comparisons: number
  /** Writes the file; throws with a sentence when it cannot. */
  onDownload(options: DataExportOptions): void
  onClose(): void
}

export function ChartDataDialog({ source, studies, comparisons, onDownload, onClose }: Props) {
  const id = useId()
  const [range, setRange] = useState<'all' | 'visible'>('all')
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set(studies.map((s) => s.id)))
  const [withComparisons, setWithComparisons] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const download = () => {
    setError('')
    try {
      onDownload({
        range,
        // In the chart's own order, whatever order they were ticked in.
        studies: studies.filter((study) => chosen.has(study.id)).map((study) => study.id),
        comparisons: withComparisons,
      })
      onClose()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The chart data could not be exported')
    }
  }
  const row = cn(
    '-mx-1 flex min-h-7 cursor-pointer items-center gap-2 rounded-md px-1 text-sm leading-5 text-foreground transition-colors duration-120 hover:bg-raised',
    TOUCH
  )

  return (
    <div
      className={cn(SCRIM, 'pointer-events-auto')}
      role="presentation"
      onMouseDown={(event) => event.target === event.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        className={cn(PANEL, 'max-h-[calc(100%-24px)] w-[320px]')}
      >
        <div className="shrink-0 px-5 pt-5">
          <h4 id={`${id}-title`} className={TITLE}>
            Download chart data
          </h4>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pt-3 pb-5">
          {/* The symbol and interval the file holds. It wraps rather than
              cuts, so a long contract name keeps its interval in view. */}
          <p className="font-mono text-xs leading-4 break-words text-text-2">{source}</p>
          <fieldset className="m-0 flex min-w-0 flex-col border-0 p-0">
            <legend className={cn(MICRO, 'mb-1 p-0')}>Bars</legend>
            {(
              [
                ['all', 'All loaded bars'],
                ['visible', 'Bars on screen'],
              ] as const
            ).map(([value, label]) => (
              <label key={value} className={row}>
                <input
                  type="radio"
                  name={`${id}-range`}
                  value={value}
                  checked={range === value}
                  onChange={() => setRange(value)}
                  className={RADIO}
                />
                {label}
              </label>
            ))}
          </fieldset>
          <fieldset className="m-0 flex min-w-0 flex-col border-0 p-0">
            <legend className={cn(MICRO, 'mb-1 p-0')}>Studies</legend>
            {studies.length === 0 && (
              <p className="py-1 text-xs leading-4 text-text-2">No studies on this chart</p>
            )}
            {studies.map((study) => (
              <label key={study.id} className={row}>
                <TickBox
                  checked={chosen.has(study.id)}
                  onChange={(next) =>
                    setChosen((previous) => {
                      const out = new Set(previous)
                      if (next) out.add(study.id)
                      else out.delete(study.id)
                      return out
                    })
                  }
                />
                <span className="min-w-0 truncate">{study.name}</span>
              </label>
            ))}
          </fieldset>
          {comparisons > 0 && (
            <label className={row}>
              <TickBox checked={withComparisons} onChange={setWithComparisons} />
              Comparison closes ({comparisons})
            </label>
          )}
          {error && (
            <p role="alert" className="text-xs leading-4 text-loss">
              {error}
            </p>
          )}
        </div>
        <div className={cn(FOOTER, 'justify-end')}>
          <Button type="button" variant="outline" onClick={onClose} className={TOUCH_BUTTON}>
            Cancel
          </Button>
          <Button type="button" onClick={download} className={TOUCH_BUTTON}>
            Download CSV
          </Button>
        </div>
      </div>
    </div>
  )
}

/**
 * The levels of a ladder drawing (Fibonacci retracement and extension, the
 * fans, the time zone, the Gann pair), one row each: shown or not, the ratio,
 * the colour and the label, plus Add level and Reset.
 *
 * The draw tier works out the levels, their default ladder, the conventional
 * colour of a ratio and the text a level prints; the terminal hands those over
 * through `DrawLevels`. This component only edits a copy and passes the whole
 * list back on every change, which the terminal writes to every selected ladder
 * drawing as one undo step.
 */
import type { FibLevel } from 'openalgo-charts/draw'
import { useId, useState } from 'react'
import { Button } from '@/components/ui/button'
import { type DrawLevels, nextLevelRatio } from '@/lib/trading/drawingActions'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { TickBox } from './TickBox'

interface Props {
  levels: DrawLevels
  onChange(levels: FibLevel[]): void
  onLabels(on: boolean): void
}

/** A colour an `<input type="color">` takes: six-digit hex, lower case. */
function hexOf(color: string | undefined): string | null {
  return typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : null
}

const copy = (levels: readonly FibLevel[]): FibLevel[] => levels.map((level) => ({ ...level }))

/**
 * A ratio or label field: the raised ground and edge of every input, at 28.
 * `outline-none` at rest also sets the style the focus outline reads, so focus
 * names `outline-solid` again or its 2px ring never draws.
 */
const field =
  'h-7 w-full min-w-0 rounded-md border border-edge bg-raised px-2 font-mono text-xs text-foreground outline-none placeholder:text-text-3 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'
/** A ratio field keeps its full width for the figure: no spin buttons, the arrow keys still step it. */
const ratioField = `${field} [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none`

export function DrawingLevelsEditor({ levels: source, onChange, onLabels }: Props) {
  const [list, setList] = useState<FibLevel[]>(() => copy(source.levels))
  // Rows are keyed by a counter, not by ratio: two levels may share a ratio
  // while one is being retyped, and React must not merge them.
  const [keys, setKeys] = useState<number[]>(() => source.levels.map((_, i) => i))
  // react-doctor-disable-next-line react-doctor/no-derived-useState -- the editor is a draft of the levels as they stood when the panel opened; DrawingStyleBar closes the panel, unmounting this editor, on any new selection
  const [labels, setLabels] = useState(source.showLabels)
  const labelsId = useId()

  const commit = (next: FibLevel[], nextKeys = keys) => {
    setList(next)
    setKeys(nextKeys)
    onChange(copy(next))
  }
  const edit = (i: number, change: (level: FibLevel) => void) => {
    const next = copy(list)
    change(next[i])
    commit(next)
  }

  return (
    // Narrow panes: the pane less the panel's padding and edge and the bar's
    // 6 from each side, so the remove column is never cut off.
    <div className="w-72 max-w-[calc(100cqw-30px)]">
      <div className="mb-2 flex h-6 items-center justify-between">
        <span className="text-xs font-medium text-foreground">Levels</span>
        {labels !== null && (
          <label htmlFor={labelsId} className="flex items-center gap-2 text-xs text-text-2">
            <TickBox
              id={labelsId}
              checked={labels}
              onChange={(next) => {
                setLabels(next)
                onLabels(next)
              }}
            />
            Show labels
          </label>
        )}
      </div>
      {/* The scroll box clips at its padding, so 4 of padding, given back by
          the margin, keeps the first and last rows' focus rings whole. */}
      <div className="-m-1 grid max-h-[46vh] gap-1 overflow-y-auto p-1">
        {list.length === 0 && (
          <p className="py-1 text-xs text-text-2">No levels. Add one, or reset to the defaults.</p>
        )}
        {list.map((level, i) => {
          const name = level.label || source.label(level.ratio)
          return (
            <div
              key={keys[i]}
              className={`grid grid-cols-[16px_64px_24px_1fr_24px] items-center gap-2 ${
                level.enabled === false ? 'opacity-50' : ''
              }`}
            >
              <TickBox
                label={`Show level ${name}`}
                checked={level.enabled !== false}
                onChange={(next) =>
                  edit(i, (l) => {
                    // Shown is the default, so a shown level carries no flag.
                    if (next) delete l.enabled
                    else l.enabled = false
                  })
                }
              />
              <input
                type="number"
                step="0.001"
                aria-label={`Level ${name} ratio`}
                defaultValue={level.ratio}
                className={ratioField}
                onBlur={(e) => {
                  // react-doctor-disable-next-line react-doctor/no-unguarded-numeric-input-parse -- the next statement restores the last good ratio and returns when the field is blank or the value is not finite, before value is used
                  const value = Number(e.target.value)
                  // A blank or unreadable ratio keeps the last good one.
                  if (e.target.value.trim() === '' || !Number.isFinite(value)) {
                    e.target.value = String(level.ratio)
                    return
                  }
                  if (value !== level.ratio)
                    edit(i, (l) => {
                      l.ratio = value
                    })
                }}
              />
              <input
                type="color"
                aria-label={`Level ${name} colour`}
                value={hexOf(level.color) ?? hexOf(source.color(level.ratio)) ?? '#787b86'}
                // The browser's own swatch, flattened to the 24 square the
                // other swatches use.
                className="size-6 cursor-pointer appearance-none rounded-sm border border-line-strong bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring [&::-moz-color-swatch]:rounded-[3px] [&::-moz-color-swatch]:border-0 [&::-webkit-color-swatch-wrapper]:p-0 [&::-webkit-color-swatch]:rounded-[3px] [&::-webkit-color-swatch]:border-0"
                onChange={(e) =>
                  edit(i, (l) => {
                    l.color = e.target.value
                  })
                }
              />
              <input
                type="text"
                aria-label={`Level ${name} label`}
                defaultValue={level.label ?? ''}
                placeholder={source.label(level.ratio)}
                spellCheck={false}
                className={field}
                onBlur={(e) => {
                  const value = e.target.value.trim()
                  if (value === (level.label ?? '')) return
                  edit(i, (l) => {
                    if (value === '') delete l.label
                    else l.label = value
                  })
                }}
              />
              <button
                type="button"
                aria-label={`Remove level ${name}`}
                className="flex size-6 items-center justify-center rounded-sm text-text-2 transition-colors duration-120 hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none"
                onClick={() =>
                  commit(
                    list.filter((_, j) => j !== i),
                    keys.filter((_, j) => j !== i)
                  )
                }
              >
                <ChromeIcon id="close" />
              </button>
            </div>
          )
        })}
      </div>
      <div className="mt-2 flex gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            const ratio = nextLevelRatio(list)
            commit(
              [...list, { ratio, color: source.color(ratio) }],
              [...keys, Math.max(-1, ...keys) + 1]
            )
          }}
        >
          Add level
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto"
          onClick={() => {
            const base = Math.max(-1, ...keys) + 1
            commit(
              copy(source.defaults),
              source.defaults.map((_, i) => base + i)
            )
          }}
        >
          Reset
        </Button>
      </div>
    </div>
  )
}

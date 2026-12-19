/**
 * Chart settings form: the dialog behind the toolbar's gear.
 *
 * The chart engine is canvas-only and ships no DOM, so it describes its own
 * settings declaratively -- `chartSettingsSchema` returns the tabs and their
 * controls, `readChartSettings` the current values, `applyChartSettings` takes
 * a patch. Nothing here hardcodes a setting, so a control the engine adds in a
 * later version appears without a change to this file.
 *
 * It reuses `SettingsField` from the indicator dialog because the engine
 * deliberately describes chart settings with the same input vocabulary. The one
 * widget it adds is `colorPair`: a bullish/bearish pair is one row, and drawing
 * it as two stacked colour rows costs three times the height for the property a
 * trader changes most.
 */
import { useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { conditionHolds } from '@/lib/trading/inputConditions'
import type {
  ChartSettingsField,
  ChartSettingsPairField,
  ChartSettingsRequest,
} from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { CloseButton } from './dialogs/DialogParts'
import {
  BODY,
  FOOTER,
  FOOTER_ACTIONS,
  FORM_COLUMNS,
  HEADER,
  MICRO,
  PANEL,
  SCRIM,
  SWATCH,
  TAB_RULE,
  TAB_STRIP,
  TITLE,
  TOUCH,
  TOUCH_BUTTON,
  tabClass,
} from './dialogs/dialogLook'
import { SettingsField } from './IndicatorSettingsDialog'
import { TickBox } from './TickBox'

type Value = string | number | boolean

interface Props {
  req: ChartSettingsRequest | null
  onApply(patch: Record<string, Value>): void
  onClose(): void
}

const isPair = (f: ChartSettingsField): f is ChartSettingsPairField => f.type === 'colorPair'

export function ChartSettingsDialog({ req, onApply, onClose }: Props) {
  const [values, setValues] = useState<Record<string, Value>>({})
  const [tabId, setTabId] = useState<string>('')

  useEffect(() => {
    setValues(req ? { ...req.values } : {})
    setTabId(req?.initialTab ?? req?.tabs[0]?.id ?? '')
  }, [req])

  // Attached before the form is painted. The form mounts on its first opening,
  // and a passive effect can run after the first paint, so an Escape pressed
  // the moment the form appeared went unheard. The host's onClose is read when
  // the key is pressed, so a new one does not re-attach the listener.
  const close = useEffectEvent(onClose)
  useLayoutEffect(() => {
    if (!req) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [req])

  const tab = useMemo(
    () => req?.tabs.find((t) => t.id === tabId) ?? req?.tabs[0] ?? null,
    [req, tabId]
  )

  /**
   * What reset restores: this terminal's own baseline, handed over by the host.
   *
   * Deliberately NOT assembled from the schema's per-control defaults, even
   * though every engine input publishes one. Those are the ENGINE's defaults,
   * and this host does not build a bare engine chart: it turns the corner
   * session clock and the bar countdown on at construction, and the grid is
   * owned by the context menu under a separate key. Resetting to the schema
   * would switch off chrome nobody touched and pick a fight over the grid.
   * See `snapshotChartDefaults` for where the baseline is taken.
   *
   * Colours in it are the chart's ACTIVE THEME's, not a fixed palette, so
   * resetting in dark mode restores the dark candles rather than the light ones.
   */
  const defaults = useMemo(() => req?.defaults ?? {}, [req])

  /**
   * Whether anything, on any tab, currently deviates. Drives the reset
   * control's disabled state, which is the honest answer to "is this chart
   * already at defaults" and cheaper to read than hunting five tabs for a
   * changed swatch.
   */
  const deviates = useMemo(
    () => Object.entries(defaults).some(([k, v]) => values[k] !== undefined && values[k] !== v),
    [defaults, values]
  )

  /**
   * Six tabs at the strip's type size are wider than the dialog, so the strip
   * scrolls sideways. The current tab is brought fully into it, with the
   * strip's own 20 of padding beside it, so a tab pressed at the clipped edge
   * is never left half shown. Only the strip scrolls, never the page.
   */
  const stripRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const strip = stripRef.current
    const index = req && tab ? req.tabs.findIndex((t) => t.id === tab.id) : -1
    const current = strip?.children[index]
    if (!strip || !(current instanceof HTMLElement)) return
    const left = current.offsetLeft - 20
    const right = current.offsetLeft + current.offsetWidth + 20 - strip.clientWidth
    if (strip.scrollLeft > left) strip.scrollLeft = left
    else if (strip.scrollLeft < right) strip.scrollLeft = right
  }, [req, tab])

  if (!req || !tab) return null

  const set = (key: string, v: unknown) => setValues((prev) => ({ ...prev, [key]: v as Value }))

  // A control that means something only beside another one (a point and
  // figure box size in fixed mode) shows only then. The empty state reads this
  // list too, so a tab whose every control is hidden says so.
  const shownInputs = tab.inputs.filter(
    (f) => isPair(f) || !f.visibleWhen || conditionHolds(f.visibleWhen, values)
  )

  /**
   * Send only what changed. The engine writes exactly the keys it is handed, so
   * a one-control edit stays a one-key patch -- which is also what gets
   * persisted, keeping a pane's stored settings to what the user actually
   * chose rather than a snapshot of every default.
   */
  const apply = () => {
    const patch: Record<string, Value> = {}
    for (const [k, v] of Object.entries(values)) {
      if (req.values[k] !== v) patch[k] = v
    }
    if (Object.keys(patch).length) onApply(patch)
    onClose()
  }

  return (
    <div
      className={SCRIM}
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      role="presentation"
    >
      <div className={cn(PANEL, 'w-[380px]')}>
        {/* Title */}
        <div className={HEADER}>
          <h3 className={TITLE}>Chart settings</h3>
          <CloseButton onClick={onClose} />
        </div>

        {/* Tabs. Five of them, so the row scrolls rather than wraps: a wrapped
            tab strip changes the dialog's height as you move between tabs.

            `shrink-0` is load-bearing, and its absence was a real bug. The
            fields panel below is `flex-1`, i.e. `flex: 1 1 0%`, and a flex item
            whose basis is 0 has a *scaled shrink factor of 0*: it absorbs none
            of the overflow when the dialog hits `max-h`. The browser took the
            excess out of the only children with a non-zero basis instead, this
            strip among them, squeezing it from 28px to 16.6px. `overflow-x-auto`
            also computes `overflow-y` to `auto`, so the squeezed strip clipped
            rather than spilled, and it clipped exactly the descender band: the
            `p` in `Appearance` and the `g` in `Trading` lost their tails while
            `Price`, `Readout` and `Axes` looked untouched. It only reproduced on
            those two tabs because their panels are the tall ones, so they are
            the ones that push the dialog into its `max-h` in the first place.

            The strip and each tab are both pinned now: the strip is a fixed 36
            high (`h-9`) inside a `shrink-0` wrapper that draws its hairline,
            and each tab is `shrink-0` with `leading-5`, so the row's height is
            deterministic rather than a function of whatever leading it sits
            in. */}
        <div className={TAB_RULE}>
          <div ref={stripRef} className={TAB_STRIP}>
            {req.tabs.map((t) => (
              <button
                type="button"
                key={t.id}
                onClick={() => setTabId(t.id)}
                className={tabClass(t.id === tab.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        {/* Fields */}
        <div className={BODY}>
          {tab.description && (
            <p className="mb-4 text-xs leading-4 text-text-2">{tab.description}</p>
          )}
          <div className={cn(FORM_COLUMNS, 'gap-y-2')}>
            {groupsOf(shownInputs).map(([heading, group]) => (
              <FieldGroup
                key={`${tab.id}-${heading}`}
                heading={heading}
                fields={group}
                tabId={tab.id}
                values={values}
                onChange={set}
              />
            ))}
          </div>
          {shownInputs.length === 0 && (
            <p className="py-3 text-sm text-text-2">Nothing to configure here.</p>
          )}
        </div>

        {/* Footer: secondary action bottom left, confirming action last.

            Reset covers EVERY tab, not the visible one. The engine has no
            "reset the chart" call, so this is assembled from the per-control
            defaults the schema already declares, and a reset that silently
            stopped at the tab you happened to be looking at would be the kind
            of half-truth worth not shipping. It is deferred like every other
            edit here: it fills the form, and Cancel still walks away from it. */}
        <div className={FOOTER}>
          <Button
            type="button"
            variant="ghost"
            className={TOUCH_BUTTON}
            disabled={!deviates}
            onClick={() => setValues((prev) => ({ ...prev, ...defaults }))}
            title={
              deviates
                ? 'Restore every control on every tab to its default'
                : 'Every control is already at its default'
            }
          >
            Reset to defaults
          </Button>
          <div className={FOOTER_ACTIONS}>
            <Button type="button" variant="outline" onClick={onClose} className={TOUCH_BUTTON}>
              Cancel
            </Button>
            <Button type="button" onClick={apply} className={TOUCH_BUTTON}>
              Ok
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}

/** Controls bucketed by their `group` sub-heading, in first-seen order. */
function groupsOf(fields: ChartSettingsField[]): [string, ChartSettingsField[]][] {
  const out = new Map<string, ChartSettingsField[]>()
  for (const f of fields) {
    const k = f.group ?? ''
    const list = out.get(k) ?? []
    list.push(f)
    out.set(k, list)
  }
  return [...out]
}

/** One sub-heading and the rows under it. Both span the full two-column grid. */
function FieldGroup({
  heading,
  fields,
  tabId,
  values,
  onChange,
}: {
  heading: string
  fields: ChartSettingsField[]
  tabId: string
  values: Record<string, Value>
  onChange(key: string, v: unknown): void
}) {
  return (
    <>
      {heading && <div className={cn(MICRO, 'col-span-2 pt-3 first:pt-0')}>{heading}</div>}
      {fields.map((f) =>
        isPair(f) ? (
          <ColorPairRow key={f.key} field={f} values={values} onChange={onChange} />
        ) : (
          <SettingsField
            key={f.key}
            field={f}
            id={`chart-${tabId}-${f.key}`}
            value={values[f.key]}
            onChange={(v) => onChange(f.key, v)}
            lane
          />
        )
      )}
    </>
  )
}

/**
 * `[x] Borders   [up] [down]` -- two swatches on one labelled row.
 *
 * The checkbox is drawn only when the pair actually has a visibility flag
 * behind it. A candle body is always painted, so a checkbox there would be a
 * control that does nothing; its label keeps the checkbox's lane instead, so
 * every label in the form starts at the same place.
 */
export function ColorPairRow({
  field,
  values,
  onChange,
}: {
  field: ChartSettingsPairField
  values: Record<string, Value>
  onChange(key: string, v: unknown): void
}) {
  const enabledKey = field.enabled?.key
  const on = enabledKey ? values[enabledKey] !== false : true

  return (
    <>
      <div className={cn('flex min-h-7 min-w-0 items-center gap-2', TOUCH)}>
        {enabledKey ? (
          <TickBox
            id={`chart-${enabledKey}`}
            checked={on}
            onChange={(next) => onChange(enabledKey, next)}
            label={field.label}
          />
        ) : (
          <span aria-hidden="true" className="size-4 shrink-0" />
        )}
        <span className="min-w-0 text-sm leading-5 break-words text-foreground">{field.label}</span>
      </div>
      <div className={cn('flex items-center gap-2', !on && 'pointer-events-none opacity-50')}>
        {[field.up, field.down].map((side) => (
          <input
            key={side.key}
            type="color"
            value={
              typeof values[side.key] === 'string' ? (values[side.key] as string) : side.default
            }
            onChange={(e) => onChange(side.key, e.target.value)}
            aria-label={`${field.label} ${side.label}`}
            title={side.label}
            className={SWATCH}
          />
        ))}
      </div>
    </>
  )
}

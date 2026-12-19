/**
 * Indicator settings form, in the shape a charting package uses: title bar,
 * Inputs / Style tabs, a two-column label→control grid, and a footer with
 * Defaults on the left and Cancel / Ok on the right.
 *
 * The chart engine is canvas-only and ships no DOM, so it emits
 * `indicatorSettings` and the host renders this. Every field comes from the
 * descriptor — its value `inputs` and the generated per-plot style inputs — so
 * one component covers MACD, Bollinger, Supertrend and anything you register,
 * with no indicator-specific code.
 *
 * A value input's `group` is a heading the rows under it sit beneath, and its
 * `tooltip` is a line of help under its row. Both are how a script explains
 * itself (`stdlib.md` 13.2): a label has to be short enough for the grid, and
 * the sentence saying what the number actually does has nowhere else to go.
 *
 * One place where a study has to be told apart from a JavaScript indicator: an
 * OpenScript interval input takes only the language's timeframes, so its
 * choices are rebuilt from the terminal's (see `openscriptIntervals.ts`).
 *
 * On a transformed chart (Heikin Ashi, Renko, range bars, line break) the
 * Inputs tab leads with Compute on: the elements drawn, or the raw bars under
 * them. It is not one of the study's own inputs, so it is held apart from them
 * and handed back beside the patch.
 */
import {
  Fragment,
  type ReactNode,
  useCallback,
  useEffect,
  useEffectEvent,
  useInsertionEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Button } from '@/components/ui/button'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { numberProblem, pickedPrice } from '@/lib/trading/inputValidation'
import { isScriptInstance } from '@/lib/trading/openscriptFiles'
import { scriptIntervalChoices } from '@/lib/trading/openscriptIntervals'
import type { IndicatorField, IndicatorSettingsRequest, InputPick } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { CloseButton, SelectCaret } from './dialogs/DialogParts'
import {
  BODY,
  FIELD,
  FOOTER,
  FOOTER_ACTIONS,
  FORM_COLUMNS,
  HEADER,
  MICRO,
  PANEL,
  SCRIM,
  SCRIM_BARE,
  SWATCH,
  TAB_RULE,
  TAB_STRIP,
  TITLE,
  TOUCH,
  TOUCH_BUTTON,
  tabClass,
} from './dialogs/dialogLook'
import { PlotStyleRow } from './PlotStyleRow'
import { TickBox } from './TickBox'

type BarSource = NonNullable<IndicatorSettingsRequest['barSource']>

/** The Compute on row, drawn by the same control as the study's own selects. */
const BAR_SOURCE_FIELD: IndicatorField = {
  key: 'barSource',
  type: 'select',
  label: 'Compute on',
  options: [
    { label: 'Chart bars', value: 'chart' },
    { label: 'Underlying bars', value: 'underlying' },
  ],
  tooltip:
    'Chart bars are the bricks or candles drawn. Underlying bars are the time bars they are built from, read at the bar each one completed on.',
}

interface Props {
  req: IndicatorSettingsRequest | null
  /**
   * The chart's own interval, as the terminal holds it (`5m`, `D`).
   *
   * What "Chart interval" means for an OpenScript study, which cannot store an
   * empty interval the way a JavaScript indicator can. Without it that choice
   * is left out rather than guessed.
   */
  chartInterval?: string
  /** `barSource` is passed only when the form offered the choice. */
  onApply(instanceId: string, patch: Record<string, unknown>, barSource?: BarSource): void
  onDefaults(instanceId: string): Promise<Record<string, unknown> | null>
  onClose(): void
  /**
   * Take the next click on the chart as this input's value. Returns the
   * cancel; `onValue` gets null when the pick ends without one. Absent, the
   * form offers no Pick buttons.
   */
  onPick?(field: IndicatorField, onValue: (value: InputPick | null) => void): () => void
}

/** Input types a click on the chart can fill: a price, a bar time, or a wall clock. */
const PICKABLE = new Set(['price', 'timestamp', 'time'])

/** The form's values after a pick, the paired time included when the input has one. */
function withPick(
  values: Record<string, unknown>,
  field: IndicatorField,
  pick: InputPick,
  inputs: readonly IndicatorField[]
): Record<string, unknown> {
  const out = { ...values }
  if (field.type === 'price') {
    if (pick.price !== undefined) out[field.key] = pickedPrice(pick.price)
    const pair = field.timeKey ? inputs.find((f) => f.key === field.timeKey) : undefined
    if (pair) out[pair.key] = pair.type === 'time' ? pick.clock : pick.time
  } else if (field.type === 'time') {
    if (pick.clock !== undefined) out[field.key] = pick.clock
  } else if (pick.time !== undefined) out[field.key] = pick.time
  return out
}

/** A field as the dialog draws it: the terminal's shape, help text included. */
export type SettingsFieldShape = IndicatorField

const SOURCES = ['open', 'high', 'low', 'close', 'hl2', 'hlc3', 'ohlc4']
const LINE_STYLES = ['solid', 'dashed', 'dotted']

/**
 * Input types the engine defines as strings the indicator parses itself, so the
 * dialog's job is a text box and a hint of the shape rather than a widget per
 * type. A session picker would be a different control that still has to hand
 * back the same string.
 *
 * 'time' (2.4.0) is a wall-clock instant in the chart's timezone, carried as a
 * string rather than as epoch seconds precisely so a layout saved in one zone
 * restores to the same clock in another. It is a text box for the same reason
 * a session is: the value is the string.
 */
const TEXT_TYPES = new Set(['text', 'time'])
const TEXT_PLACEHOLDER: Record<string, string | undefined> = {
  time: 'YYYY-MM-DD HH:MM',
}

/** Shared control chrome: the dense forms' 28 high field box. */
export const CONTROL = FIELD

/** Input types drawn by a control of their own rather than the number box. */
const NOT_NUMBER = new Set(['boolean', 'color', 'source', 'select', 'interval', ...TEXT_TYPES])

/**
 * Below 768, where a number box is too narrow for its carets side by side
 * and the places its figure needs, the carets stack, each 44 wide. A study's
 * own number needs seven places, more than any built-in study starts with;
 * a price or a bar time beside Pick needs ten, as many as an epoch second
 * has. The box is the container the carets measure. Two sets, because each
 * class has to be written out whole.
 */
const STACK_UNDER = {
  number: {
    pair: 'max-md:@max-[11rem]:flex-col',
    rule: 'max-md:@max-[11rem]:h-px max-md:@max-[11rem]:w-auto',
    button: 'max-md:@max-[11rem]:flex-1',
    up: 'max-md:@max-[11rem]:rounded-tr-[5px]',
    down: 'max-md:@max-[11rem]:rounded-tr-none',
  },
  pick: {
    pair: 'max-md:@max-[13rem]:flex-col',
    rule: 'max-md:@max-[13rem]:h-px max-md:@max-[13rem]:w-auto',
    button: 'max-md:@max-[13rem]:flex-1',
    up: 'max-md:@max-[13rem]:rounded-tr-[5px]',
    down: 'max-md:@max-[13rem]:rounded-tr-none',
  },
}

export function IndicatorSettingsDialog({
  req,
  chartInterval,
  onApply,
  onDefaults,
  onClose,
  onPick,
}: Props) {
  const [values, setValues] = useState<Record<string, unknown>>({})
  /** The input waiting for a click on the chart, and how to stop waiting. */
  const [picking, setPicking] = useState<{ label: string; kind: string; cancel(): void } | null>(
    null
  )
  const pickingRef = useRef(picking)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    pickingRef.current = picking
  })
  // A form closed mid-pick takes the pick with it.
  useEffect(() => () => pickingRef.current?.cancel(), [])
  const [barSource, setBarSource] = useState<BarSource | undefined>(undefined)
  const [tab, setTab] = useState<'inputs' | 'style'>('inputs')
  const script = req !== null && isScriptInstance(req.instanceId)

  /**
   * Stored values, with every OpenScript interval spelled the language's way.
   *
   * An empty interval, which is what "Chart interval" stored before, and a
   * broker code such as `D` are both refused at load with OS6001, so a study
   * holding one is not running. Showing it as the choice it maps to means Ok
   * puts it right; showing it as stored would leave the select disagreeing
   * with the value behind it.
   */
  const normalise = useCallback(
    (given: Record<string, unknown>): Record<string, unknown> => {
      if (!req || !script) return given
      const out = { ...given }
      for (const f of req.inputs) {
        if (f.type !== 'interval') continue
        out[f.key] = scriptIntervalChoices(f.options, chartInterval, given[f.key]).value
      }
      return out
    },
    [req, script, chartInterval]
  )

  useEffect(() => {
    setValues(req ? normalise({ ...req.values }) : {})
    setBarSource(req?.barSource)
    setTab(req && req.inputs.length === 0 && req.barSource === undefined ? 'style' : 'inputs')
  }, [req, normalise])

  // Escape calls the newest `onClose` without the listener being added again
  // each time a parent passes a new one.
  const close = useEffectEvent(onClose)
  // Attached before the form is painted. The form mounts on its first opening,
  // and a passive effect can run after the first paint, so an Escape pressed
  // the moment the form appeared went unheard.
  useLayoutEffect(() => {
    if (!req) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      // Escape while picking puts the form back rather than closing it.
      if (pickingRef.current) pickingRef.current.cancel()
      else close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [req])

  const fields: SettingsFieldShape[] = useMemo(() => {
    if (!req) return []
    if (tab === 'style') return req.styleInputs
    if (!script) return req.inputs
    return req.inputs.map((f) =>
      f.type === 'interval'
        ? { ...f, options: scriptIntervalChoices(f.options, chartInterval, values[f.key]).choices }
        : f
    )
  }, [req, tab, script, chartInterval, values])

  if (!req) return null

  const set = (key: string, v: unknown) => setValues((prev) => ({ ...prev, [key]: v }))
  const startPick = (field: IndicatorField) => {
    if (!onPick || pickingRef.current) return
    let finished = false
    const cancel = onPick(field, (pick) => {
      finished = true
      setPicking(null)
      if (pick) setValues((prev) => withPick(prev, field, pick, req.inputs))
    })
    if (!finished)
      setPicking({ label: field.label, kind: field.type === 'price' ? 'price' : 'time', cancel })
  }
  const apply = () => {
    // A number the engine would refuse keeps the form open on the tab that
    // holds it, where its message already says what is wrong.
    const refused = [
      ...req.inputs.map((field) => ['inputs', field] as const),
      ...req.styleInputs.map((field) => ['style', field] as const),
    ].find(([, field]) => field.key in values && numberProblem(field, values[field.key]))
    if (refused) {
      setTab(refused[0])
      return
    }
    if (barSource === undefined) onApply(req.instanceId, values)
    else onApply(req.instanceId, values, barSource)
    onClose()
  }
  const reset = async () => {
    const d = await onDefaults(req.instanceId)
    if (d) setValues(normalise(d))
    if (barSource !== undefined) setBarSource('chart')
  }

  const tabs: { key: 'inputs' | 'style'; label: string; n: number }[] = [
    {
      key: 'inputs',
      label: 'Inputs',
      n: req.inputs.length + (req.barSource === undefined ? 0 : 1),
    },
    { key: 'style', label: 'Style', n: req.styleInputs.length },
  ]

  return (
    <div
      className={picking ? cn(SCRIM_BARE, 'pointer-events-none') : SCRIM}
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      role="presentation"
    >
      {picking && (
        <output className="pointer-events-auto absolute top-3 left-1/2 z-10 flex max-w-[calc(100%-24px)] -translate-x-1/2 items-center gap-3 rounded-lg border border-line bg-overlay py-1.5 pr-1.5 pl-3 text-xs leading-4 text-foreground shadow-overlay">
          <span>
            Click the chart to pick the {picking.kind} for{' '}
            <span className="font-semibold">{picking.label}</span>
          </span>
          <Button type="button" variant="outline" size="xs" onClick={() => picking.cancel()}>
            Cancel
          </Button>
        </output>
      )}
      <div className={cn(PANEL, 'w-[340px]', picking && 'invisible')}>
        {/* Title */}
        <div className={HEADER}>
          <h3 className={TITLE}>{req.name}</h3>
          <CloseButton onClick={onClose} />
        </div>

        {/* Tabs: the current one carries the accent rule. A tab with nothing
            to set stays in the row, disabled. */}
        <div className={TAB_RULE}>
          <div className={TAB_STRIP}>
            {tabs.map((t) => (
              <button
                type="button"
                key={t.key}
                disabled={t.n === 0}
                onClick={() => setTab(t.key)}
                className={cn(
                  tabClass(tab === t.key),
                  t.n === 0 && 'cursor-not-allowed opacity-50 hover:text-text-2'
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        {/* Fields */}
        <div className={BODY}>
          {tab === 'style' ? (
            // One row per plot — the generated style inputs are flat, but each
            // carries its plot title as `group`, so they regroup cleanly.
            <div className="flex flex-col gap-3">
              {groupsOf(fields).map(([title, group]) => (
                <PlotStyleRow
                  key={title}
                  title={title}
                  fields={group}
                  values={values}
                  onChange={set}
                />
              ))}
            </div>
          ) : (
            <div className={cn(FORM_COLUMNS, 'gap-y-3')}>
              {barSource !== undefined && (
                <SettingsField
                  field={BAR_SOURCE_FIELD}
                  id={`${req.instanceId}-barSource`}
                  value={barSource}
                  onChange={(v) => setBarSource(v === 'underlying' ? 'underlying' : 'chart')}
                />
              )}
              {inputGroupsOf(fields).map(([heading, group]) => (
                <Fragment key={heading}>
                  {heading !== '' && (
                    <h4 className={cn(MICRO, 'col-span-2 pt-2 first:pt-0')}>{heading}</h4>
                  )}
                  {group.map((f) => (
                    <SettingsField
                      key={f.key}
                      field={f}
                      id={`${req.instanceId}-${f.key}`}
                      value={values[f.key]}
                      onChange={(v) => set(f.key, v)}
                      onPick={onPick && PICKABLE.has(f.type) ? () => startPick(f) : undefined}
                    />
                  ))}
                </Fragment>
              ))}
            </div>
          )}
          {fields.length === 0 && (tab === 'style' || barSource === undefined) && (
            <p className="py-3 text-sm text-text-2">Nothing to configure here.</p>
          )}
        </div>

        {/* Footer: Defaults at the left, Cancel and Ok at the right. */}
        <div className={FOOTER}>
          <Button
            type="button"
            variant="outline"
            onClick={() => void reset()}
            className={cn('pr-[9px] text-text-2 hover:text-foreground', TOUCH_BUTTON)}
          >
            Defaults
            <ChromeIcon id="chevron-down" className="text-text-3" />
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

/** Style inputs, bucketed by the plot they belong to, in first-seen order. */
function groupsOf(fields: IndicatorField[]): [string, IndicatorField[]][] {
  const out = new Map<string, IndicatorField[]>()
  for (const f of fields) {
    const k = f.group ?? f.label
    const list = out.get(k) ?? []
    list.push(f)
    out.set(k, list)
  }
  return [...out]
}

/**
 * Value inputs, bucketed under their `group` heading in first-seen order.
 *
 * Bucketed rather than headed wherever the group changes, because the language
 * says a group is a heading the dialog groups rows under: a script that
 * declares a second "Bands" input further down the file means it to sit with
 * the first, not under a second "Bands" heading. Rows with no group keep the
 * empty key and are drawn without a heading.
 */
function inputGroupsOf(fields: SettingsFieldShape[]): [string, SettingsFieldShape[]][] {
  const out = new Map<string, SettingsFieldShape[]>()
  for (const f of fields) {
    const k = f.group ?? ''
    const list = out.get(k) ?? []
    list.push(f)
    out.set(k, list)
  }
  return [...out]
}

/**
 * One label -> control row, rendered by the field's declared type.
 *
 * Exported because the chart settings dialog renders the same vocabulary: the
 * engine describes its own settings with `IndicatorInput`, so both forms share
 * one control set and a new widget only has to be written once.
 */
export function SettingsField({
  field,
  id,
  value,
  onChange,
  onPick,
  lane = false,
}: {
  field: SettingsFieldShape
  id: string
  value: unknown
  onChange(v: unknown): void
  /** Offer a Pick button that fills this input from a click on the chart. */
  onPick?: () => void
  /**
   * Draw a yes/no setting as its checkbox ahead of the label, and indent
   * every other label by the checkbox's lane so the labels line up. The
   * chart settings form does this; a study's form keeps the label first.
   */
  lane?: boolean
}) {
  const off = !!field.unavailable
  // Below 768 a row with carets or a Pick button puts its label on a line of
  // its own, and the control takes the form's width. The carets are then two
  // 44 targets side by side, and the figure keeps room to read: beside the
  // label a phone panel leaves the control 120, and the pair alone takes 90.
  const ownLine = !!onPick || !NOT_NUMBER.has(field.type)
  const label = (
    <label
      htmlFor={id}
      title={field.unavailable}
      className={cn(
        'min-w-0 text-sm leading-5',
        off ? 'text-text-3' : 'text-foreground',
        // Wraps rather than cuts: two inputs can share their first words
        // ("Look Back Period ..."), and only the rest tells them apart.
        'break-words',
        lane && field.type !== 'boolean' && 'pl-6',
        // 4 above its control whatever the form's row gap, as the notes sit.
        ownLine && (lane ? 'max-md:col-span-2 max-md:-mb-1' : 'max-md:col-span-2 max-md:-mb-2')
      )}
    >
      {field.label}
    </label>
  )
  // The declaration's help text, on its own line under the row and spanning
  // both columns. Written out rather than hidden behind a hover, because a
  // hover is not there on a touch screen or to a keyboard, and the sentence is
  // the part of the row that says what the number does.
  const helpId = field.tooltip ? `${id}-help` : undefined
  const problem = numberProblem(field, value)
  const errorId = problem ? `${id}-error` : undefined
  const describedBy = [helpId, errorId].filter(Boolean).join(' ') || undefined
  // The note rows sit 4 under their row, whatever the form's row gap.
  const note = cn('col-span-2 text-xs leading-4', lane ? '-mt-1 pl-6' : '-mt-2')
  const pick = onPick ? (
    <button
      type="button"
      onClick={onPick}
      disabled={off}
      aria-label={`Pick ${field.label} on the chart`}
      className="h-7 shrink-0 rounded-md border border-edge px-[7px] text-xs leading-4 font-medium text-text-2 transition-colors duration-120 hover:border-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 max-md:h-11 max-md:min-w-11"
    >
      Pick
    </button>
  ) : null
  const notes = (
    <>
      {field.tooltip && (
        <p id={helpId} className={cn(note, lane ? 'text-text-3' : 'text-text-2')}>
          {field.tooltip}
        </p>
      )}
      {problem && (
        <p id={errorId} aria-live="polite" className={cn(note, 'text-loss')}>
          {problem}
        </p>
      )}
    </>
  )
  const row = (control: ReactNode) => (
    <>
      {label}
      {pick ? (
        <div className="flex w-full min-w-0 items-center gap-1 max-md:col-span-2">
          {control}
          {pick}
        </div>
      ) : (
        control
      )}
      {notes}
    </>
  )

  if (field.type === 'boolean') {
    const box = <TickBox id={id} checked={value === true} onChange={onChange} disabled={off} />
    if (lane) {
      return (
        <>
          <div className={cn('col-span-2 flex min-h-7 items-center gap-2', TOUCH)}>
            {box}
            {label}
          </div>
          {notes}
        </>
      )
    }
    return row(box)
  }

  if (field.type === 'color') {
    const v = typeof value === 'string' ? value : '#4f8cff'
    return row(
      <div className="flex items-center gap-2">
        <input
          id={id}
          type="color"
          disabled={off}
          value={v}
          onChange={(e) => onChange(e.target.value)}
          aria-label={field.label}
          aria-describedby={helpId}
          // A colour control is a swatch, not a bar: square and small enough
          // that a column of them reads as a palette rather than as blocks.
          // Native swatch chrome is bulky, so it is clipped to a flat chip.
          className={SWATCH}
        />
      </div>
    )
  }

  // 'interval' (2.4.0) is a select like the others: the terminal fills its
  // options with the intervals this broker actually serves, so a study can
  // never be handed a timeframe the feed cannot answer. Falling back to the
  // chart's own interval (the empty value) is what an unfilled list means.
  // An OpenScript study arrives here with its options already rebuilt, since
  // the language takes neither the empty value nor a code such as `D`.
  if (field.type === 'source' || field.type === 'select' || field.type === 'interval') {
    const opts = field.options
      ? field.options.map((o) => ({ label: o.label, value: String(o.value) }))
      : field.type === 'interval'
        ? [{ label: 'Chart interval', value: '' }]
        : (field.type === 'source' ? SOURCES : LINE_STYLES).map((o) => ({
            label: o.charAt(0).toUpperCase() + o.slice(1),
            value: o,
          }))
    return row(
      <div className="relative w-full min-w-0">
        <select
          id={id}
          disabled={off}
          value={String(value ?? '')}
          onChange={(e) => onChange(e.target.value)}
          aria-describedby={helpId}
          className={cn(CONTROL, 'w-full cursor-pointer appearance-none truncate pr-6')}
        >
          {opts.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <SelectCaret />
      </div>
    )
  }

  // Everything below falls through to the number control, so a string-valued
  // input needs its own branch: `<input type="number">` rejects a value like
  // '0915-1015' outright and renders an empty box with spinner arrows.
  if (TEXT_TYPES.has(field.type)) {
    return row(
      <input
        id={id}
        type="text"
        disabled={off}
        value={typeof value === 'string' ? value : ''}
        onChange={(e) => onChange(e.target.value)}
        placeholder={TEXT_PLACEHOLDER[field.type]}
        aria-describedby={helpId}
        className={cn(CONTROL, 'w-full min-w-0 font-mono')}
      />
    )
  }

  const step = field.step ?? 1
  const nudge = (dir: 1 | -1) => {
    const cur = Number(value)
    const next = (Number.isFinite(cur) ? cur : 0) + dir * step
    const clamped = Math.min(
      field.max ?? Number.POSITIVE_INFINITY,
      Math.max(field.min ?? -Number.POSITIVE_INFINITY, next)
    )
    // Step can be fractional (0.5 thickness); round to its precision so the
    // value never drifts into 1.4000000000000001.
    onChange(Number(clamped.toFixed(String(step).split('.')[1]?.length ?? 0)))
  }
  // Below 768 the carets sit side by side after the figure, in DOM order, so
  // the screen reads as focus moves. Each is 44 wide and as tall as the box,
  // and reaches over the box's hairlines to a 44 target. The box stops
  // clipping for that, so the carets round their own corners.
  const stack = pick ? STACK_UNDER.pick : STACK_UNDER.number
  const stepButton = cn(
    'flex w-5 flex-1 items-center justify-center text-text-2 transition-colors duration-120 hover:bg-pressed hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 max-md:relative max-md:w-11 max-md:flex-none max-md:before:absolute max-md:before:inset-x-0 max-md:before:-inset-y-px',
    stack.button
  )
  return row(
    <div
      className={cn(
        CONTROL,
        // The box takes the field's look and its focus outline; the input in
        // it draws nothing of its own. FIELD's outline is keyed to the box's
        // own focus, which a div never has, so the box draws it while the
        // input inside has the keyboard.
        'flex w-full min-w-0 items-stretch overflow-hidden p-0 focus-within:border-brand has-[input:focus-visible]:outline-solid has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-ring',
        '@container max-md:overflow-visible',
        // A row with Pick spans the form through the wrapper that holds both.
        !pick && 'max-md:col-span-2',
        problem && 'border-loss focus-within:border-loss'
      )}
    >
      <input
        id={id}
        type="number"
        disabled={off}
        value={typeof value === 'number' || typeof value === 'string' ? String(value) : ''}
        min={field.min}
        max={field.max}
        step={step}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
        aria-describedby={describedBy}
        aria-invalid={problem ? true : undefined}
        // The native spinner is a bright, oversized chrome control; ours
        // matches the theme and is always visible.
        className="w-full min-w-0 bg-transparent px-[7px] text-right font-mono text-xs tabular-nums text-foreground outline-none max-md:text-base [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
      />
      <span
        className={cn('flex shrink-0 flex-col border-l border-line max-md:flex-row', stack.pair)}
      >
        <button
          type="button"
          aria-label="Increase"
          disabled={off}
          onClick={() => nudge(1)}
          className={cn(stepButton, stack.up)}
        >
          <ChromeIcon id="chevron-up" size={12} className="size-3" />
        </button>
        <span
          aria-hidden="true"
          className={cn('h-px bg-line max-md:h-auto max-md:w-px', stack.rule)}
        />
        <button
          type="button"
          aria-label="Decrease"
          disabled={off}
          onClick={() => nudge(-1)}
          className={cn(stepButton, 'max-md:rounded-r-[5px]', stack.down)}
        >
          <ChromeIcon id="chevron-down" size={12} className="size-3" />
        </button>
      </span>
    </div>
  )
}

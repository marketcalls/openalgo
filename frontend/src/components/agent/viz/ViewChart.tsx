/**
 * The Chart a view draws: line, area, bar, pie, donut or scatter, in the
 * Intelligent UI library's chart colours.
 *
 * @openuidev/react-components 0.0.6, which the library's own Chart draws with,
 * starts every value axis at 0, writes ticks as K and M, takes x labels as
 * written and cuts them short, and draws a donut as a thin coloured ring over
 * grey wedges, with no prop to change any of it. So the Chart keeps the
 * library's arguments and is drawn here:
 *
 * - A column of moments is named on the Indian clock, and only the x labels
 *   that fit whole are drawn (`lib/agent/chartAxes.ts`).
 * - Line, area and scatter fit their data; bars and stacked areas start at 0.
 * - Numbers are written in Indian grouping, never K or M.
 * - A series is named by the label the view gave it, or by its field in words;
 *   a chart of one series has no legend.
 * - While a Query it reads runs again, the chart keeps its frame, dimmed.
 */

import { type ComponentRenderer, useDataSources } from '@openuidev/react-lang'
import {
  type CSSProperties,
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
  useLayoutEffect,
  useMemo,
  useState,
} from 'react'
import {
  axisNumber,
  type CategoryAxis,
  categoryAxis,
  labelWidth,
  momentStyle,
  plottable,
  readMoments,
  seriesName,
  shownTicks,
  valueScale,
  valueText,
} from '@/lib/agent/chartAxes'
import { CHART_COLOURS, viewTokens } from '@/lib/agent/viewTokens'
import { formatDateTimeIst, formatIstLabel, formatPercent } from '@/lib/trading/format'

/** A Chart's arguments, as the library's Chart takes them, and the series' labels. */
export interface ChartProps {
  type?: string
  data?: unknown
  x?: string | null
  series?: string[] | null
  format?: string | null
  stacked?: boolean | null
  height?: number | null
  labels?: string[] | null
}

type Row = Record<string, unknown>
type Values = Array<Array<number | null>>
type Cartesian = 'line' | 'area' | 'bar'

const FALLBACK_WIDTH = 560
const PLOT_HEIGHT = 220
const TOP = 8
const RIGHT = 8
const AXIS_HEIGHT = 22
const TICK_STYLE = { fontSize: 11, fontVariantNumeric: 'tabular-nums' } as const

const colourOf = (index: number) => CHART_COLOURS[index % CHART_COLOURS.length]

function rowsOf(data: unknown): Row[] {
  return Array.isArray(data)
    ? data.filter(
        (row): row is Row => typeof row === 'object' && row !== null && !Array.isArray(row)
      )
    : []
}

/** The x column: the one the view named, or else the first text column, as the library picks it. */
function categoryOf(rows: Row[], x: unknown): string {
  if (typeof x === 'string' && x) return x
  const first = rows[0] ?? {}
  const keys = Object.keys(first)
  return keys.find((key) => typeof first[key] === 'string') ?? keys[0] ?? ''
}

/** The value columns: the ones the view named, or else every number column but x. */
function seriesOf(rows: Row[], category: string, series: unknown): string[] {
  if (Array.isArray(series) && series.length > 0)
    return series.filter((field): field is string => typeof field === 'string' && field !== '')
  const first = rows[0] ?? {}
  return Object.keys(first).filter((key) => key !== category && typeof first[key] === 'number')
}

function numberOf(value: unknown): number | null {
  if (typeof value === 'number') return plottable(value) ? value : null
  if (typeof value !== 'string' || !value.trim()) return null
  const parsed = Number(value)
  return plottable(parsed) ? parsed : null
}

function useWidth(): [(node: HTMLDivElement | null) => void, number] {
  const [node, setNode] = useState<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    if (!node) return
    setWidth(node.clientWidth)
    const observer = new ResizeObserver(() => setWidth(node.clientWidth))
    observer.observe(node)
    return () => observer.disconnect()
  }, [node])
  return [setNode, width || FALLBACK_WIDTH]
}

/** Whether a Query this chart's rows come from is being read again. */
function useRereading(statementId: string | undefined): boolean {
  const sources = useDataSources()
  if (!sources || !statementId) return false
  const reads = sources.components[statementId]?.props.data?.queries ?? []
  return reads.some((name) => sources.queries[name]?.loading === true)
}

const round = (value: number) => Math.round(value * 10) / 10

interface ReadoutRow {
  colour: string
  value: string
  name: string
}

interface Readout {
  x: number
  title: string
  rows: ReadoutRow[]
}

const TOOLTIP_STYLE: CSSProperties = {
  position: 'absolute',
  top: 4,
  zIndex: 1,
  pointerEvents: 'none',
  whiteSpace: 'nowrap',
  padding: '6px 8px',
  fontSize: 12,
  lineHeight: '16px',
  color: viewTokens.ink,
  background: viewTokens.canvas,
  border: `1px solid ${viewTokens.border}`,
  borderRadius: 8,
  boxShadow: '0 2px 8px rgb(0 0 0 / 0.08)',
}

function Tooltip({ readout, width }: { readout: Readout; width: number }) {
  const flip = readout.x > width / 2
  const side = flip ? { right: width - readout.x + 12 } : { left: readout.x + 12 }
  return (
    <div data-chart-readout="" style={{ ...TOOLTIP_STYLE, ...side }}>
      <div style={{ color: viewTokens.muted, fontSize: 11 }}>{readout.title}</div>
      {readout.rows.map((row) => (
        <div
          key={`${row.colour} ${row.name}`}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          <span
            aria-hidden="true"
            style={{ width: 10, height: 2, borderRadius: 1, background: row.colour }}
          />
          <span style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>{row.value}</span>
          <span style={{ color: viewTokens.muted }}>{row.name}</span>
        </div>
      ))}
    </div>
  )
}

function Legend({ names, mark }: { names: string[]; mark: 'line' | 'block' }) {
  if (names.length < 2) return null
  const swatch: CSSProperties =
    mark === 'line'
      ? { width: 12, height: 2, borderRadius: 1 }
      : { width: 10, height: 10, borderRadius: 2 }
  return (
    <ul
      aria-label="Legend"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: '4px 12px',
        margin: '8px 0 0',
        padding: 0,
        listStyle: 'none',
        fontSize: 12,
        color: viewTokens.muted,
      }}
    >
      {names
        .map((name, index) => ({ name, colour: colourOf(index) }))
        .map(({ name, colour }) => (
          <li key={`${colour} ${name}`} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span aria-hidden="true" style={{ ...swatch, background: colour }} />
            {name}
          </li>
        ))}
    </ul>
  )
}

function stackOf(values: Values): { bases: number[][]; tops: number[][] } {
  const count = values[0]?.length ?? 0
  const up = new Array<number>(count).fill(0)
  const down = new Array<number>(count).fill(0)
  const bases: number[][] = []
  const tops: number[][] = []
  for (const series of values) {
    const base: number[] = []
    const top: number[] = []
    series.forEach((value, index) => {
      const amount = value ?? 0
      const pile = amount >= 0 ? up : down
      base.push(pile[index])
      pile[index] += amount
      top.push(pile[index])
    })
    bases.push(base)
    tops.push(top)
  }
  return { bases, tops }
}

function linePath(points: Array<[number, number] | null>): string {
  let path = ''
  let drawing = false
  for (const point of points) {
    if (!point) {
      drawing = false
      continue
    }
    path += `${drawing ? 'L' : 'M'}${round(point[0])},${round(point[1])}`
    drawing = true
  }
  return path
}

function areaPath(tops: Array<[number, number] | null>, bases: Array<[number, number]>): string {
  let path = ''
  let run: number[] = []
  const close = () => {
    if (run.length === 0) return
    const upper = run.map((index) => tops[index] as [number, number])
    const lower = run.map((index) => bases[index]).reverse()
    path += `M${[...upper, ...lower].map(([x, y]) => `${round(x)},${round(y)}`).join('L')}Z`
    run = []
  }
  tops.forEach((point, index) => {
    if (point) run.push(index)
    else close()
  })
  close()
  return path
}

/** A bar from its baseline to its end, the end rounded and the baseline square. */
function barPath(x: number, width: number, from: number, to: number, rounded: boolean): string {
  const radius = rounded ? Math.min(4, width / 2, Math.abs(to - from)) : 0
  const [l, r, b, t] = [round(x), round(x + width), round(from), round(to)]
  if (radius === 0) return `M${l},${b}H${r}V${t}H${l}Z`
  const inward = to < from ? radius : -radius
  return `M${l},${b}V${round(to + inward)}Q${l},${t} ${round(x + radius)},${t}H${round(x + width - radius)}Q${r},${t} ${r},${round(to + inward)}V${b}Z`
}

interface SeriesMarks {
  points: Array<[number, number] | null>
  line: string
  area: string
  bars: Array<{ index: number; d: string }>
  /** Points with no neighbour to draw a line to, so they would not show. */
  dots: Array<{ index: number; x: number; y: number }>
}

function lonePoints(points: Array<[number, number] | null>): SeriesMarks['dots'] {
  return points.flatMap((point, index) =>
    point && !points[index - 1] && !points[index + 1] ? [{ index, x: point[0], y: point[1] }] : []
  )
}

function seriesMarks(
  kind: Cartesian,
  values: Values,
  stacks: ReturnType<typeof stackOf> | null,
  centre: (index: number) => number,
  y: (value: number) => number,
  baseline: number,
  band: number
): SeriesMarks[] {
  const groups = stacks ? 1 : values.length
  const inner = stacks ? band * 0.7 : band * 0.8
  const barWidth = Math.max(1, Math.min(24, (inner - (groups - 1) * 2) / groups))
  const span = groups * barWidth + (groups - 1) * 2
  const outermost = (series: number, index: number, value: number) =>
    values.slice(series + 1).every((later) => {
      const next = later[index]
      return !next || Math.sign(next) !== Math.sign(value)
    })
  return values.map((row, series) => {
    const points = row.map((value, index): [number, number] | null => {
      if (stacks) return [centre(index), y(stacks.tops[series][index])]
      return value === null ? null : [centre(index), y(value)]
    })
    if (kind === 'bar') {
      const bars = row.flatMap((value, index) => {
        if (value === null || value === 0) return []
        const x = centre(index) - span / 2 + (stacks ? 0 : series * (barWidth + 2))
        const from = stacks ? y(stacks.bases[series][index]) : baseline
        const to = stacks ? y(stacks.tops[series][index]) : y(value)
        const rounded = !stacks || outermost(series, index, value)
        return [{ index, d: barPath(x, barWidth, from, to, rounded) }]
      })
      return { points, line: '', area: '', bars, dots: [] }
    }
    const bases = row.map((_, index): [number, number] => [
      centre(index),
      stacks ? y(stacks.bases[series][index]) : baseline,
    ])
    return {
      points,
      line: linePath(points),
      area: kind === 'area' ? areaPath(points, bases) : '',
      bars: [],
      dots: lonePoints(points),
    }
  })
}

function CartesianChart({
  kind,
  axis,
  names,
  values,
  stacked,
  plotHeight,
  width,
  label,
}: {
  kind: Cartesian
  axis: CategoryAxis
  names: string[]
  values: Values
  stacked: boolean
  plotHeight: number
  width: number
  label: string
}) {
  const [pointed, setPointed] = useState<number | null>(null)
  const count = axis.ticks.length
  const hover = pointed !== null && pointed < count ? pointed : null
  const layout = useMemo(() => {
    const stacks = stacked ? stackOf(values) : null
    const domain = stacks
      ? [...stacks.bases.flat(), ...stacks.tops.flat()]
      : values.flat().filter((value): value is number => value !== null)
    const scale = valueScale(
      domain,
      Math.max(2, Math.round(plotHeight / 50)),
      kind === 'bar' || stacked
    )
    const format = axisNumber(scale)
    const yTicks = scale.ticks.map((tick) => ({ tick, text: format(tick) }))
    const left = Math.ceil(Math.max(24, ...yTicks.map(({ text }) => labelWidth(text))) + 10)
    const right = width - RIGHT
    const plotWidth = Math.max(1, right - left)
    const band = plotWidth / count
    const centre = (index: number) => {
      if (kind === 'bar') return left + band * (index + 0.5)
      return count === 1 ? left + plotWidth / 2 : left + (plotWidth * index) / (count - 1)
    }
    const y = (value: number) =>
      TOP + ((scale.high - value) / (scale.high - scale.low)) * plotHeight
    const baseline = y(Math.min(Math.max(0, scale.low), scale.high))
    return {
      yTicks: yTicks.map(({ tick, text }) => ({ tick, text, y: round(y(tick)) })),
      left,
      right,
      plotWidth,
      band,
      centre,
      marks: seriesMarks(kind, values, stacks, centre, y, baseline, band),
      xTicks: shownTicks(axis.ticks, centre, width),
    }
  }, [axis, values, stacked, plotHeight, width, kind, count])
  const { yTicks, left, right, plotWidth, band, centre, marks, xTicks } = layout

  const indexAt = (event: ReactPointerEvent<SVGSVGElement>) => {
    const offset = event.clientX - event.currentTarget.getBoundingClientRect().left - left
    let raw = 0
    if (kind === 'bar') raw = Math.floor(offset / band)
    else if (count > 1) raw = Math.round((offset / plotWidth) * (count - 1))
    return Math.min(count - 1, Math.max(0, raw))
  }
  const readout: Readout | null =
    hover === null
      ? null
      : {
          x: centre(hover),
          title: axis.names[hover],
          rows: names.flatMap((name, series) => {
            const value = values[series][hover]
            return value === null
              ? []
              : [{ colour: colourOf(series), value: valueText(value), name }]
          }),
        }
  const height = TOP + plotHeight + AXIS_HEIGHT

  return (
    <>
      <div style={{ position: 'relative' }}>
        <svg
          role="img"
          aria-label={label}
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          style={{ display: 'block', overflow: 'visible' }}
          onPointerMove={(event) => setPointed(indexAt(event))}
          onPointerLeave={() => setPointed(null)}
        >
          {hover !== null && kind === 'bar' ? (
            <rect
              x={round(left + band * hover)}
              y={TOP}
              width={round(band)}
              height={plotHeight}
              fill={viewTokens.surface}
            />
          ) : null}
          {yTicks.map(({ tick, text, y }) => (
            <g key={tick}>
              <line
                x1={left}
                x2={right}
                y1={y}
                y2={y}
                stroke={viewTokens.border}
                strokeWidth={1}
                shapeRendering="crispEdges"
              />
              <text
                data-axis="y"
                x={left - 8}
                y={y}
                textAnchor="end"
                dominantBaseline="middle"
                fill={viewTokens.muted}
                style={TICK_STYLE}
              >
                {text}
              </text>
            </g>
          ))}
          {xTicks.map(({ index, x }) => (
            <text
              key={index}
              data-axis="x"
              x={round(x)}
              y={TOP + plotHeight + 15}
              textAnchor="middle"
              fill={viewTokens.muted}
              style={TICK_STYLE}
            >
              {axis.ticks[index]}
            </text>
          ))}
          {marks.map((mark, series) => (
            <g key={series} data-series={names[series]}>
              {mark.area ? <path d={mark.area} fill={colourOf(series)} fillOpacity={0.12} /> : null}
              {mark.line ? (
                <path
                  d={mark.line}
                  fill="none"
                  stroke={colourOf(series)}
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              ) : null}
              {mark.dots.map((dot) => (
                <circle
                  key={dot.index}
                  cx={round(dot.x)}
                  cy={round(dot.y)}
                  r={3}
                  fill={colourOf(series)}
                />
              ))}
              {mark.bars.map((bar) => (
                <path
                  key={bar.index}
                  d={bar.d}
                  fill={colourOf(series)}
                  stroke={stacked ? viewTokens.canvas : undefined}
                  strokeWidth={stacked ? 1 : undefined}
                />
              ))}
            </g>
          ))}
          {hover !== null && kind !== 'bar' ? (
            <g>
              <line
                x1={round(centre(hover))}
                x2={round(centre(hover))}
                y1={TOP}
                y2={TOP + plotHeight}
                stroke={viewTokens.muted}
                strokeWidth={1}
                shapeRendering="crispEdges"
              />
              {marks.map((mark, series) => {
                const point = mark.points[hover]
                return point ? (
                  <circle
                    key={series}
                    cx={round(point[0])}
                    cy={round(point[1])}
                    r={4}
                    fill={colourOf(series)}
                    stroke={viewTokens.canvas}
                    strokeWidth={2}
                  />
                ) : null
              })}
            </g>
          ) : null}
        </svg>
        {readout && readout.rows.length > 0 ? <Tooltip readout={readout} width={width} /> : null}
      </div>
      <Legend names={names} mark={kind === 'line' ? 'line' : 'block'} />
    </>
  )
}

const PIE_SIZE = 200
/** Six chart colours, so a seventh slice would repeat one: the smallest share of the rest is one slice. */
const MAX_SLICES = CHART_COLOURS.length

function slicePath(radius: number, hole: number, start: number, end: number): string {
  const at = (r: number, angle: number) =>
    `${round(r * Math.cos(angle))},${round(r * Math.sin(angle))}`
  if (end - start >= Math.PI * 2 - 1e-9) {
    const ring = (r: number) => `M${-r},0A${r},${r} 0 1,0 ${r},0A${r},${r} 0 1,0 ${-r},0Z`
    return hole > 0 ? `${ring(radius)}${ring(hole)}` : ring(radius)
  }
  const large = end - start > Math.PI ? 1 : 0
  const outer = `M${at(radius, start)}A${radius},${radius} 0 ${large},1 ${at(radius, end)}`
  if (hole === 0) return `${outer}L0,0Z`
  return `${outer}L${at(hole, end)}A${hole},${hole} 0 ${large},0 ${at(hole, start)}Z`
}

function PieChart({
  names,
  values,
  donut,
  percent,
  width,
  label,
}: {
  names: string[]
  values: Array<number | null>
  donut: boolean
  percent: boolean
  width: number
  label: string
}) {
  const [hover, setHover] = useState<{ slice: number; x: number } | null>(null)
  const slices = useMemo(() => {
    const kept = names.flatMap((name, index) => {
      const value = values[index]
      return value !== null && value > 0 ? [{ name, value }] : []
    })
    if (kept.length <= MAX_SLICES) return kept
    const largest = [...kept].sort((a, b) => b.value - a.value)
    const rest = largest.slice(MAX_SLICES - 1).reduce((sum, slice) => sum + slice.value, 0)
    return [...largest.slice(0, MAX_SLICES - 1), { name: 'Other', value: rest }]
  }, [names, values])
  const total = slices.reduce((sum, slice) => sum + slice.value, 0)
  if (total <= 0) return null

  const beside = width >= 400
  const size = Math.min(PIE_SIZE, beside ? width / 2 : width)
  const radius = size / 2 - 2
  const hole = donut ? radius * 0.6 : 0
  const figure = (value: number) =>
    percent ? formatPercent((value / total) * 100, 1) : valueText(value)
  let turned = -Math.PI / 2
  const arcs = slices.map((slice, index) => {
    const start = turned
    turned += (slice.value / total) * Math.PI * 2
    return { ...slice, start, end: turned, colour: colourOf(index) }
  })
  const shown = hover === null ? null : arcs[hover.slice]

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: beside ? 'row' : 'column',
        alignItems: 'center',
        gap: 16,
      }}
    >
      <div style={{ position: 'relative', flex: 'none' }}>
        <svg
          role="img"
          aria-label={label}
          width={size}
          height={size}
          viewBox={`${-size / 2} ${-size / 2} ${size} ${size}`}
          style={{ display: 'block' }}
          onPointerLeave={() => setHover(null)}
        >
          {arcs.map((arc, index) => (
            <path
              key={`${arc.colour} ${arc.name}`}
              data-slice={arc.name}
              d={slicePath(radius, hole, arc.start, arc.end)}
              fill={arc.colour}
              fillRule="evenodd"
              fillOpacity={hover === null || hover.slice === index ? 1 : 0.55}
              stroke={viewTokens.canvas}
              strokeWidth={arcs.length > 1 ? 2 : 0}
              onPointerMove={(event) =>
                setHover({
                  slice: index,
                  x:
                    event.clientX -
                    event.currentTarget.ownerSVGElement!.getBoundingClientRect().left,
                })
              }
            />
          ))}
        </svg>
        {shown && hover ? (
          <Tooltip
            width={size}
            readout={{
              x: hover.x,
              title: shown.name,
              rows: [
                {
                  colour: shown.colour,
                  value: figure(shown.value),
                  name: percent
                    ? valueText(shown.value)
                    : formatPercent((shown.value / total) * 100, 1),
                },
              ],
            }}
          />
        ) : null}
      </div>
      <ul
        aria-label="Legend"
        style={{
          display: 'grid',
          gap: 4,
          margin: 0,
          padding: 0,
          listStyle: 'none',
          fontSize: 12,
          flex: beside ? 1 : 'none',
          width: beside ? undefined : '100%',
          minWidth: 0,
        }}
      >
        {arcs.map((arc) => (
          <li
            key={`${arc.colour} ${arc.name}`}
            style={{ display: 'flex', alignItems: 'center', gap: 8 }}
          >
            <span
              aria-hidden="true"
              style={{
                width: 10,
                height: 10,
                borderRadius: 2,
                flex: 'none',
                background: arc.colour,
              }}
            />
            <span style={{ flex: 1, minWidth: 0, color: viewTokens.muted }}>{arc.name}</span>
            <span style={{ color: viewTokens.ink, fontVariantNumeric: 'tabular-nums' }}>
              {figure(arc.value)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

const HOUR_MS = 3_600_000

/** Moments that all fall at one instant are spread an hour either side, rather than by a share of the epoch. */
function momentSpan(values: number[], moments: boolean): number[] {
  if (!moments || values.length === 0) return values
  const first = values[0]
  return values.every((value) => value === first) ? [first - HOUR_MS, first + HOUR_MS] : values
}

function ScatterChart({
  xs,
  xField,
  names,
  values,
  plotHeight,
  width,
  label,
}: {
  xs: unknown[]
  xField: string
  names: string[]
  values: Values
  plotHeight: number
  width: number
  label: string
}) {
  const [hover, setHover] = useState<{ series: number; index: number } | null>(null)
  const layout = useMemo(() => {
    const moments = readMoments(xs, xField)
    const xValues = moments ?? xs.map(numberOf)
    const ys = valueScale(
      values.flat().filter((value): value is number => value !== null),
      Math.max(2, Math.round(plotHeight / 50)),
      false
    )
    const yFormat = axisNumber(ys)
    const yTicks = ys.ticks.map((tick) => ({ tick, text: yFormat(tick) }))
    const left = Math.ceil(Math.max(24, ...yTicks.map(({ text }) => labelWidth(text))) + 10)
    const right = width - RIGHT
    const plotWidth = Math.max(1, right - left)
    const xScale = valueScale(
      momentSpan(
        xValues.filter((value): value is number => value !== null),
        moments !== null
      ),
      Math.max(2, Math.floor(plotWidth / 100)),
      false
    )
    const style = moments ? momentStyle(moments) : null
    const xFormat = style ? (ms: number) => formatIstLabel(ms, style) : axisNumber(xScale)
    const px = (value: number) =>
      left + ((value - xScale.low) / (xScale.high - xScale.low)) * plotWidth
    const py = (value: number) => TOP + ((ys.high - value) / (ys.high - ys.low)) * plotHeight
    const xLabels = xScale.ticks.map(xFormat)
    const points = values.map((series) =>
      series.flatMap((value, index) => {
        const x = xValues[index]
        return value === null || x === null || x === undefined
          ? []
          : [{ index, x: px(x), y: py(value), value }]
      })
    )
    const xName = (index: number) => {
      if (moments) return formatDateTimeIst(moments[index])
      const value = xValues[index]
      return value === null || value === undefined ? '' : valueText(value)
    }
    return {
      yTicks,
      left,
      right,
      py,
      points,
      xName,
      xTicks: shownTicks(xLabels, (index) => px(xScale.ticks[index]), width).map((tick) => ({
        ...tick,
        text: xLabels[tick.index],
      })),
    }
  }, [xs, xField, values, plotHeight, width])
  const { yTicks, left, right, py, points, xName, xTicks } = layout

  const nearest = (event: ReactPointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const cx = event.clientX - box.left
    const cy = event.clientY - box.top
    let best: { series: number; index: number } | null = null
    let closest = 24
    for (const [series, row] of points.entries()) {
      for (const point of row) {
        const distance = Math.hypot(point.x - cx, point.y - cy)
        if (distance <= closest) {
          closest = distance
          best = { series, index: point.index }
        }
      }
    }
    return best
  }
  const hovered =
    hover === null
      ? null
      : (points[hover.series]?.find((point) => point.index === hover.index) ?? null)
  const height = TOP + plotHeight + AXIS_HEIGHT

  return (
    <>
      <div style={{ position: 'relative' }}>
        <svg
          role="img"
          aria-label={label}
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          style={{ display: 'block', overflow: 'visible' }}
          onPointerMove={(event) => setHover(nearest(event))}
          onPointerLeave={() => setHover(null)}
        >
          {yTicks.map(({ tick, text }) => (
            <g key={tick}>
              <line
                x1={left}
                x2={right}
                y1={round(py(tick))}
                y2={round(py(tick))}
                stroke={viewTokens.border}
                strokeWidth={1}
                shapeRendering="crispEdges"
              />
              <text
                data-axis="y"
                x={left - 8}
                y={round(py(tick))}
                textAnchor="end"
                dominantBaseline="middle"
                fill={viewTokens.muted}
                style={TICK_STYLE}
              >
                {text}
              </text>
            </g>
          ))}
          {xTicks.map(({ index, x, text }) => (
            <text
              key={index}
              data-axis="x"
              x={round(x)}
              y={TOP + plotHeight + 15}
              textAnchor="middle"
              fill={viewTokens.muted}
              style={TICK_STYLE}
            >
              {text}
            </text>
          ))}
          {points.map((series, s) => (
            <g key={s}>
              {series.map((point) => (
                <circle
                  key={point.index}
                  cx={round(point.x)}
                  cy={round(point.y)}
                  r={hover?.series === s && hover.index === point.index ? 5 : 4}
                  fill={colourOf(s)}
                  stroke={viewTokens.canvas}
                  strokeWidth={2}
                />
              ))}
            </g>
          ))}
        </svg>
        {hover && hovered ? (
          <Tooltip
            width={width}
            readout={{
              x: hovered.x,
              title: xName(hover.index),
              rows: [
                {
                  colour: colourOf(hover.series),
                  value: valueText(hovered.value),
                  name: names[hover.series],
                },
              ],
            }}
          />
        ) : null}
      </div>
      <Legend names={names} mark="block" />
    </>
  )
}

const KIND_NAMES: Record<string, string> = {
  bar: 'Bar chart',
  line: 'Line chart',
  area: 'Area chart',
  pie: 'Pie chart',
  donut: 'Donut chart',
  scatter: 'Scatter chart',
}

/** The Chart's renderer in the view library. */
export const ViewChart: ComponentRenderer<ChartProps> = ({ props, statementId }) => {
  const [measure, width] = useWidth()
  const rereading = useRereading(statementId)
  const model = useMemo(() => {
    const rows = rowsOf(props.data)
    const category = categoryOf(rows, props.x)
    const fields = seriesOf(rows, category, props.series)
    if (rows.length === 0 || !category || fields.length === 0) return null
    const labels = Array.isArray(props.labels) ? props.labels : []
    const xs = rows.map((row) => row[category])
    return {
      xs,
      xField: category,
      axis: categoryAxis(xs, category),
      names: fields.map((field, index) => seriesName(field, labels[index])),
      values: fields.map((field) => rows.map((row) => numberOf(row[field]))),
      xName: seriesName(category),
    }
  }, [props.data, props.x, props.series, props.labels])
  if (!model) return null

  const type = typeof props.type === 'string' && props.type in KIND_NAMES ? props.type : 'bar'
  const plotHeight =
    typeof props.height === 'number' && Number.isFinite(props.height)
      ? Math.min(600, Math.max(120, props.height))
      : PLOT_HEIGHT
  const label = `${KIND_NAMES[type]}: ${model.names.join(', ')} by ${model.xName}`

  let body: ReactNode
  if (type === 'pie' || type === 'donut') {
    body = (
      <PieChart
        names={model.axis.names}
        values={model.values[0]}
        donut={type === 'donut'}
        percent={props.format === 'percent'}
        width={width}
        label={label}
      />
    )
  } else if (type === 'scatter') {
    body = (
      <ScatterChart
        xs={model.xs}
        xField={model.xField}
        names={model.names}
        values={model.values}
        plotHeight={plotHeight}
        width={width}
        label={label}
      />
    )
  } else {
    body = (
      <CartesianChart
        kind={type as Cartesian}
        axis={model.axis}
        names={model.names}
        values={model.values}
        stacked={props.stacked === true && type !== 'line'}
        plotHeight={plotHeight}
        width={width}
        label={label}
      />
    )
  }

  return (
    <div
      ref={measure}
      data-chart={type}
      aria-busy={rereading || undefined}
      style={{
        position: 'relative',
        width: '100%',
        opacity: rereading ? 0.5 : 1,
        transition: 'opacity 160ms ease',
      }}
    >
      {body}
    </div>
  )
}

/**
 * Sector Rotation: NSE sector indices, or any stocks and indices the trader
 * picks, on a four-quadrant map against a benchmark, with the trail each took
 * to get there.
 *
 * One request returns the whole map with each trail at its longest. The tail
 * slider, the visibility toggles and the zoom only change what is drawn, so
 * none of them costs a request; changing the benchmark, the timeframe, the
 * data source or the list of symbols does. Every choice is kept across visits
 * by the sector rotation store.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import html2canvas from 'html2canvas-pro'
import { Camera, CircleAlert, Info, Minus, Plus, RotateCcw, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import {
  getRotationOptions,
  getSectorRotation,
  type Quadrant,
  type RotationEntry,
  type RotationInstrument,
  type RotationPoint,
} from '@/api/sector-rotation'
import { Notice, ToolHeader, ToolPage } from '@/components/portfolio/ToolParts'
import {
  INSET,
  MICRO,
  NUM,
  RULE,
  SELECT_FIELD_SM,
  TBODY_ROW,
  TD,
  TH,
  THEAD_ROW,
} from '@/components/portfolio/toolClasses'
import { InstrumentSearch, type SearchHit } from '@/components/sector-rotation/InstrumentSearch'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import {
  instrumentKey,
  type MapInstrument,
  useSectorRotationStore,
} from '@/stores/sectorRotationStore'
import { showToast } from '@/utils/toast'

const TAIL_STEPS = [4, 6, 8, 12, 16, 20]
const ZOOM_STEPS = [1, 1.5, 2, 3, 4]
const FALLBACK_EXCHANGES = ['NSE', 'BSE', 'NSE_INDEX', 'BSE_INDEX']

const VIEW_W = 1600
const VIEW_H = 1000
const PAD_X = 60
const PAD_Y = 48

/*
 * The map's words (quadrant names, axis titles, the label at each trail head) read at 12 to
 * 13px whatever width the map is drawn at. The SVG scales with its viewBox, so a CSS size is set
 * in map units: --map-px is one screen pixel in map units, VIEW_W over the map's drawn width w.
 * The map's frame is a size container, so w is 100cqw at every viewport and rail state. CSS
 * cannot divide by a length in every browser (Firefox refuses tan(atan2()) on cqw), so across
 * each band of widths [a, b] the curve 1600/w is replaced by 1600/a + 1600/b - 1600w/(ab):
 * exact at both ends and at most 10% over between, so text renders 12.0 to 13.2px. Past the
 * last band the unit stays fixed and the text grows a little with the map. The attributes stay
 * for the image export, which draws the SVG without the page's styles.
 */
const MAP_SCALE = cn(
  '[--map-px:calc(1600px/280_+_1600px/520_-_100cqw*1600/145600)]',
  '@min-[520px]:[--map-px:calc(1600px/520_+_1600px/960_-_100cqw*1600/499200)]',
  '@min-[960px]:[--map-px:calc(1600px/960_+_1600px/1780_-_100cqw*1600/1708800)]',
  '@min-[1780px]:[--map-px:calc(1600px/1780)]'
)
const MAP_TEXT = '[font-size:calc(12*var(--map-px))]'

/** A band of labelled fields above or below the map. */
const FIELD_BAND = 'flex flex-wrap items-end gap-x-4 gap-y-3 border-b border-line py-3'
const MAP_TEXT_SIZE = 26

// These fill the `color` field every map instrument carries in the saved
// settings, so the stored shape holds. The map never draws it: trails are
// neutral, each head takes its quadrant's colour, and focus lifts one trail in
// the accent.
const SERIES_COLORS = [
  '#6366f1',
  '#eab308',
  '#22c55e',
  '#ec4899',
  '#a855f7',
  '#f59e0b',
  '#f43f5e',
  '#3b82f6',
  '#06b6d4',
  '#84cc16',
  '#f97316',
  '#d4a373',
  '#14b8a6',
  '#e879f9',
  '#10b981',
  '#2dd4bf',
  '#8b5cf6',
  '#0ea5e9',
]

const QUADRANT_LABEL: Record<Quadrant, string> = {
  leading: 'Leading',
  weakening: 'Weakening',
  lagging: 'Lagging',
  improving: 'Improving',
}

// Where a symbol stands is a reading on strength, so it takes the money colours;
// Improving has none of its own and takes info.
const QUADRANT_BADGE: Record<Quadrant, 'profit' | 'warning' | 'loss' | 'info'> = {
  leading: 'profit',
  weakening: 'warning',
  lagging: 'loss',
  improving: 'info',
}

const QUADRANT_SOFT: Record<Quadrant, string> = {
  leading: 'bg-profit-soft text-profit',
  weakening: 'bg-warning-soft text-warning',
  lagging: 'bg-loss-soft text-loss',
  improving: 'bg-info/16 text-info',
}

// SVG paint by class, so the image export reads the computed colour of the look on screen.
const QUADRANT_FILL: Record<Quadrant, string> = {
  leading: 'fill-profit',
  weakening: 'fill-warning',
  lagging: 'fill-loss',
  improving: 'fill-info',
}

const RS_INFO =
  'How a symbol is performing against the benchmark now. Above 100 is outperforming, below 100 is underperforming.'
const MOM_INFO =
  'Whether that relative performance is building or fading. Above 100 is strengthening, below 100 is weakening.'

function defaultInstruments(sectors: RotationInstrument[]): MapInstrument[] {
  return sectors.map((s, i) => ({ ...s, color: SERIES_COLORS[i % SERIES_COLORS.length] }))
}

function nextColor(used: MapInstrument[]): string {
  const taken = new Set(used.map((i) => i.color))
  return (
    SERIES_COLORS.find((c) => !taken.has(c)) ?? SERIES_COLORS[used.length % SERIES_COLORS.length]
  )
}

/** Half-width of an axis around 100, wide enough for every visible point plus a margin. */
function axisRadius(points: RotationPoint[], key: 'rs_ratio' | 'rs_momentum'): number {
  let r = 1.5
  for (const p of points) r = Math.max(r, Math.abs(p[key] - 100))
  return 1.3 * r
}

function errorMessage(err: unknown): string {
  const e = err as { response?: { data?: { message?: unknown } }; message?: string }
  const msg = e.response?.data?.message ?? e.message ?? 'The sector map could not be loaded.'
  return typeof msg === 'string' ? msg : JSON.stringify(msg)
}

/**
 * Copy each SVG element's computed paint onto its clone.
 *
 * The image export serialises the SVG on its own, without the page stylesheet,
 * so anything coloured by a theme class would come out black. Writing the
 * computed values as attributes keeps the export identical to the screen in
 * every theme.
 */
function inlineSvgPaint(original: SVGSVGElement, clone: SVGSVGElement) {
  const from = [original, ...Array.from(original.querySelectorAll('*'))]
  const to = [clone, ...Array.from(clone.querySelectorAll('*'))]
  from.forEach((el, i) => {
    const target = to[i]
    if (!target) return
    const style = getComputedStyle(el)
    target.setAttribute('fill', style.fill)
    target.setAttribute('stroke', style.stroke)
    if (el.tagName.toLowerCase() === 'text') {
      target.setAttribute('font-family', style.fontFamily)
    }
  })
}

interface HoverPoint {
  entry: RotationEntry
  point: RotationPoint
  x: number
  y: number
}

function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={text}
          className="text-text-3 hover:text-foreground inline-grid size-4 cursor-help place-items-center"
        >
          <Info aria-hidden="true" className="size-3" />
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{text}</TooltipContent>
    </Tooltip>
  )
}

function RotationMap({
  entries,
  tail,
  zoom,
  focusedId,
  onFocus,
  svgRef,
}: {
  entries: RotationEntry[]
  tail: number
  zoom: number
  focusedId: string | null
  onFocus: (id: string | null) => void
  svgRef: React.RefObject<SVGSVGElement | null>
}) {
  const [hover, setHover] = useState<HoverPoint | null>(null)

  const trails = useMemo(
    () => entries.map((e) => ({ entry: e, points: e.tail.slice(-tail) })),
    [entries, tail]
  )

  const { radiusX, radiusY } = useMemo(() => {
    const all = trails.flatMap((t) => t.points)
    return {
      radiusX: axisRadius(all, 'rs_ratio') / zoom,
      radiusY: axisRadius(all, 'rs_momentum') / zoom,
    }
  }, [trails, zoom])

  const x = (v: number) => PAD_X + ((v - (100 - radiusX)) / (2 * radiusX)) * (VIEW_W - 2 * PAD_X)
  const y = (v: number) =>
    VIEW_H - PAD_Y - ((v - (100 - radiusY)) / (2 * radiusY)) * (VIEW_H - 2 * PAD_Y)
  const cx = x(100)
  const cy = y(100)

  return (
    <div className="bg-surface @container relative aspect-[16/10] w-full overflow-hidden rounded-md border border-grid">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        className={cn('absolute inset-0 h-full w-full', MAP_SCALE)}
        role="img"
        aria-label="Sector rotation map"
        onMouseLeave={() => setHover(null)}
      >
        {/* Quadrant backgrounds, clockwise from top right. */}
        <rect
          x={cx}
          y={0}
          width={VIEW_W - cx}
          height={cy}
          className={QUADRANT_FILL.leading}
          fillOpacity={0.08}
        />
        <rect
          x={cx}
          y={cy}
          width={VIEW_W - cx}
          height={VIEW_H - cy}
          className={QUADRANT_FILL.weakening}
          fillOpacity={0.08}
        />
        <rect
          x={0}
          y={cy}
          width={cx}
          height={VIEW_H - cy}
          className={QUADRANT_FILL.lagging}
          fillOpacity={0.08}
        />
        <rect
          x={0}
          y={0}
          width={cx}
          height={cy}
          className={QUADRANT_FILL.improving}
          fillOpacity={0.08}
        />

        {/* Quadrant names as micro labels in each corner; the tint carries the colour. */}
        <g
          fontWeight={500}
          letterSpacing={1.5}
          fontSize={MAP_TEXT_SIZE}
          className={cn('fill-text-3 [letter-spacing:0.06em]', MAP_TEXT)}
        >
          <text x={40} y={60}>
            IMPROVING
          </text>
          <text x={VIEW_W - 40} y={60} textAnchor="end">
            LEADING
          </text>
          <text x={40} y={VIEW_H - 36}>
            LAGGING
          </text>
          <text x={VIEW_W - 40} y={VIEW_H - 36} textAnchor="end">
            WEAKENING
          </text>
        </g>

        <line
          x1={cx}
          x2={cx}
          y1={0}
          y2={VIEW_H}
          className="stroke-text-3"
          strokeOpacity={0.6}
          strokeDasharray="8 8"
          strokeWidth={2}
        />
        <line
          x1={0}
          x2={VIEW_W}
          y1={cy}
          y2={cy}
          className="stroke-text-3"
          strokeOpacity={0.6}
          strokeDasharray="8 8"
          strokeWidth={2}
        />

        <text
          x={VIEW_W / 2}
          y={VIEW_H - 12}
          textAnchor="middle"
          fontSize={MAP_TEXT_SIZE}
          className={cn('fill-text-2', MAP_TEXT)}
        >
          RS-Ratio
        </text>
        {/* Hung from the left edge, so a larger phone size grows into the map, not off it. */}
        <text
          x={8}
          y={VIEW_H / 2}
          textAnchor="middle"
          dominantBaseline="hanging"
          fontSize={MAP_TEXT_SIZE}
          transform={`rotate(-90 8 ${VIEW_H / 2})`}
          className={cn('fill-text-2', MAP_TEXT)}
        >
          RS-Momentum
        </text>

        {trails.map(({ entry, points }) => {
          if (points.length === 0) return null
          const key = instrumentKey(entry)
          // Trails stay neutral so forty of them never need forty hues: the label names
          // each one, its head takes its quadrant's colour, and focus lifts one in the accent.
          const focused = focusedId === key
          const dimmed = focusedId !== null && !focused
          const head = points[points.length - 1]
          const path = points.map((p) => `${x(p.rs_ratio)},${y(p.rs_momentum)}`).join(' ')
          return (
            <g
              key={key}
              opacity={dimmed ? 0.15 : 1}
              onMouseEnter={() => onFocus(key)}
              onMouseLeave={() => onFocus(null)}
            >
              <polyline
                points={path}
                fill="none"
                className={focused ? 'stroke-brand' : 'stroke-text-3'}
                strokeWidth={3}
                strokeLinejoin="round"
              />
              {points.slice(0, -1).map((p) => (
                <circle
                  key={p.date}
                  cx={x(p.rs_ratio)}
                  cy={y(p.rs_momentum)}
                  r={5}
                  className={focused ? 'fill-brand' : 'fill-text-3'}
                  onMouseEnter={() =>
                    setHover({ entry, point: p, x: x(p.rs_ratio), y: y(p.rs_momentum) })
                  }
                />
              ))}
              <circle
                cx={x(head.rs_ratio)}
                cy={y(head.rs_momentum)}
                r={12}
                className={cn(QUADRANT_FILL[entry.quadrant], 'stroke-surface')}
                strokeWidth={3}
                onMouseEnter={() =>
                  setHover({ entry, point: head, x: x(head.rs_ratio), y: y(head.rs_momentum) })
                }
              />
              <text
                x={x(head.rs_ratio) + 18}
                y={y(head.rs_momentum) + 8}
                fontSize={MAP_TEXT_SIZE}
                fontWeight={500}
                className={cn(
                  'fill-foreground stroke-surface [stroke-width:calc(3*var(--map-px))]',
                  MAP_TEXT
                )}
                strokeWidth={5}
                paintOrder="stroke"
              >
                {entry.label}
              </text>
            </g>
          )
        })}
      </svg>

      {hover && (
        <div
          className="bg-overlay border-line text-foreground shadow-overlay pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-[calc(100%+12px)] rounded-md border px-3 py-2 text-xs leading-4"
          style={{ left: `${(hover.x / VIEW_W) * 100}%`, top: `${(hover.y / VIEW_H) * 100}%` }}
        >
          <div className="font-medium">{hover.entry.label}</div>
          <div className="text-text-2 font-mono">{hover.point.date}</div>
          <div className="mt-1 font-mono tabular-nums">
            RS {hover.point.rs_ratio.toFixed(1)} / Mom. {hover.point.rs_momentum.toFixed(1)}
          </div>
        </div>
      )}
    </div>
  )
}

function RankingTable({
  entries,
  hidden,
  barsLabel,
  focusedId,
  onToggle,
  onShowAll,
  onHideAll,
  onRemove,
  onFocus,
}: {
  entries: RotationEntry[]
  hidden: Set<string>
  barsLabel: string
  focusedId: string | null
  onToggle: (key: string) => void
  onShowAll: () => void
  onHideAll: () => void
  onRemove: (key: string) => void
  onFocus: (key: string | null) => void
}) {
  const visible = entries.filter((e) => !hidden.has(instrumentKey(e))).length
  return (
    <section className="bg-surface flex h-full min-h-0 flex-col">
      <div
        className={cn(
          'flex min-h-10 items-center justify-between gap-3 border-b border-line py-2',
          INSET,
          RULE
        )}
      >
        <div className="flex items-baseline gap-2">
          <p className="text-foreground text-sm leading-5 font-semibold">Ranking</p>
          <p className="text-text-2 font-mono text-xs leading-4 tabular-nums">
            {visible} of {entries.length} visible
          </p>
        </div>
        <div className="flex gap-1" data-screenshot-ignore>
          <Button
            size="xs"
            variant="secondary"
            className="max-md:h-11 max-md:px-3"
            onClick={onShowAll}
          >
            All
          </Button>
          <Button size="xs" variant="ghost" className="max-md:h-11 max-md:px-3" onClick={onHideAll}>
            None
          </Button>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <table className="w-full text-sm leading-5">
          <thead className="bg-surface sticky top-0 z-[1]">
            <tr className={THEAD_ROW}>
              <th className={cn(TH, 'w-8')} aria-label="Visible" />
              <th className={TH}>Symbol</th>
              <th className={cn(TH, 'max-md:hidden')}>Quadrant</th>
              <th className={cn(TH, 'px-1 text-right')}>
                <span className="inline-flex items-center gap-0.5">
                  RS <InfoTip text={RS_INFO} />
                </span>
              </th>
              <th className={cn(TH, 'px-1 text-right')}>
                <span className="inline-flex items-center gap-0.5">
                  Mom. <InfoTip text={MOM_INFO} />
                </span>
              </th>
              <th className={cn(TH, 'px-2 text-right max-md:hidden')}>{barsLabel}</th>
              <th className={cn(TH, 'w-8')} aria-label="Remove" />
            </tr>
          </thead>
          <tbody>
            {entries.map((e) => {
              const key = instrumentKey(e)
              const off = hidden.has(key)
              return (
                <tr
                  key={key}
                  className={cn(
                    TBODY_ROW,
                    'hover:bg-raised transition-colors',
                    off && 'opacity-40',
                    focusedId === key && 'bg-raised'
                  )}
                  onMouseEnter={() => !off && onFocus(key)}
                  onMouseLeave={() => onFocus(null)}
                >
                  <td className={TD}>
                    {/* A 16 box (14 inside its edge) with a 44 target on phones. */}
                    <Checkbox
                      checked={!off}
                      onCheckedChange={() => onToggle(key)}
                      aria-label={`Show ${e.label}`}
                      className="relative max-md:after:absolute max-md:after:-inset-[15px] max-md:after:content-['']"
                    />
                  </td>
                  <td className={cn(TD, 'px-1')} title={`${e.symbol} (${e.exchange})`}>
                    <span className="[overflow-wrap:anywhere]">{e.label}</span>
                    {/* Phones: the quadrant and the bar count sit under the label, so the row
                        fits the width and its remove button stays on screen. */}
                    <span className="mt-1 flex items-center gap-2 md:hidden">
                      <Badge variant={QUADRANT_BADGE[e.quadrant]}>
                        {QUADRANT_LABEL[e.quadrant]}
                      </Badge>
                      <span className="text-text-3 text-xs leading-4">
                        {barsLabel}{' '}
                        <span className="text-text-2 font-mono tabular-nums">
                          {e.bars_in_quadrant}
                        </span>
                      </span>
                    </span>
                  </td>
                  <td className={cn(TD, 'px-1 max-md:hidden')}>
                    <Badge variant={QUADRANT_BADGE[e.quadrant]}>{QUADRANT_LABEL[e.quadrant]}</Badge>
                  </td>
                  <td className={cn(TD, NUM, 'px-1 max-md:align-top')}>{e.rs_ratio.toFixed(1)}</td>
                  <td className={cn(TD, NUM, 'px-1 max-md:align-top')}>
                    {e.rs_momentum.toFixed(1)}
                  </td>
                  <td className={cn(TD, NUM, 'px-2 max-md:hidden')}>{e.bars_in_quadrant}</td>
                  <td className={cn(TD, 'py-0')}>
                    <button
                      type="button"
                      aria-label={`Remove ${e.label}`}
                      onClick={() => onRemove(key)}
                      data-screenshot-ignore
                      className="text-text-3 hover:bg-raised hover:text-foreground focus-visible:outline-ring grid size-7 place-items-center rounded-sm focus-visible:outline-2 max-md:size-11"
                    >
                      <X aria-hidden="true" className="size-3.5" />
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function MethodologyDialog() {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" className="gap-1.5 max-md:h-11">
          <Info aria-hidden="true" className="size-3.5" />
          Methodology
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>How the map is built</DialogTitle>
          <DialogDescription>
            Each dot is a sector index, stock or index measured against the benchmark you pick.
          </DialogDescription>
        </DialogHeader>
        <div className="text-foreground space-y-3 text-sm leading-5">
          <p>
            <span className="font-medium">RS-Ratio</span> (horizontal) shows whether the symbol's
            recent relative strength against the benchmark is running above its longer trend.{' '}
            <span className="font-medium">RS-Momentum</span> (vertical) shows whether that relative
            strength is still accelerating. Both are centred on 100, and recent bars count most.
          </p>
          <p>
            Bars are daily sessions, or weeks ending Friday built from daily closes. Only sessions
            both the symbol and the benchmark traded are used, so a newly listed index shows a
            shorter trail until enough history builds up. The Days or Weeks column counts
            consecutive bars in the current quadrant.
          </p>
          <ul className="grid grid-cols-2 gap-2 text-xs">
            <li className={cn('rounded-md p-2', QUADRANT_SOFT.leading)}>
              Leading: strong and rising
            </li>
            <li className={cn('rounded-md p-2', QUADRANT_SOFT.weakening)}>
              Weakening: strong but slowing
            </li>
            <li className={cn('rounded-md p-2', QUADRANT_SOFT.improving)}>
              Improving: weak but turning up
            </li>
            <li className={cn('rounded-md p-2', QUADRANT_SOFT.lagging)}>
              Lagging: weak and falling
            </li>
          </ul>
          <p className="text-text-2 text-xs leading-4">
            Symbols usually rotate clockwise: Improving, Leading, Weakening, Lagging. The map
            describes where they stand today; it does not predict what happens next.
          </p>
        </div>
      </DialogContent>
    </Dialog>
  )
}

export default function SectorRotation() {
  const { apiKey } = useAuthStore()
  const store = useSectorRotationStore()
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const [isCapturing, setIsCapturing] = useState(false)
  const captureRef = useRef<HTMLDivElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  // Phones read the map first: the tail, the data source and the search move
  // below the ranking. They are rendered there rather than moved with CSS order, so focus
  // and reading order follow the screen at every width.
  const phone = useMediaQuery(PHONE_QUERY)

  const { data: options } = useQuery({
    queryKey: ['sector-rotation', 'options'],
    queryFn: getRotationOptions,
    staleTime: Number.POSITIVE_INFINITY,
  })

  const defaults = useMemo(() => defaultInstruments(options?.sectors ?? []), [options])
  const onMap = store.instruments ?? defaults
  const maxInstruments = options?.max_instruments ?? 40
  const requested = store.instruments
    ? store.instruments.map(({ symbol, exchange, label }) => ({ symbol, exchange, label }))
    : []
  // An empty request means the default sectors to the server, so a list the
  // trader emptied is never sent: it would fetch every sector they removed.
  const isEmptyMap = store.instruments !== null && store.instruments.length === 0

  const {
    data: result,
    error,
    isFetching,
    isPending,
  } = useQuery({
    queryKey: [
      'sector-rotation',
      store.benchmark,
      store.timeframe,
      store.source,
      requested.map(instrumentKey).join(','),
    ],
    queryFn: () =>
      getSectorRotation({
        apikey: apiKey ?? '',
        benchmark: store.benchmark,
        timeframe: store.timeframe,
        source: store.source,
        instruments: requested,
      }),
    enabled: !!apiKey && !isEmptyMap,
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: false,
  })

  const hidden = useMemo(() => new Set(store.hidden), [store.hidden])
  // Rows follow the order of the list on the map, so a symbol just added lands
  // where the trader expects it rather than wherever the server put it.
  const entries = useMemo(() => {
    const placed = new Map((result?.instruments ?? []).map((e) => [instrumentKey(e), e]))
    return onMap.map((i) => placed.get(instrumentKey(i))).filter((e): e is RotationEntry => !!e)
  }, [result, onMap])
  const visibleEntries = entries.filter((e) => !hidden.has(instrumentKey(e)))
  // A previous result can still be on screen while the next loads; only report
  // symbols that are still on the trader's list.
  const unavailable = (result?.unavailable ?? []).filter((u) =>
    onMap.some((i) => instrumentKey(i) === instrumentKey(u))
  )
  // A row removed while hovered never fires its mouse-leave, so a focus on a
  // symbol no longer drawn is dropped rather than dimming every other trail.
  const activeFocus =
    focusedId && visibleEntries.some((e) => instrumentKey(e) === focusedId) ? focusedId : null
  const tailStep = Math.min(store.tailStep, TAIL_STEPS.length - 1)
  const zoomStep = Math.min(store.zoomStep, ZOOM_STEPS.length - 1)
  const tail = TAIL_STEPS[tailStep]
  const isWeekly = store.timeframe === 'weekly'
  const benchmarkLabel =
    options?.benchmarks.find((b) => b.symbol === store.benchmark)?.label ?? store.benchmark

  const isOnMap = (hit: { symbol: string; exchange: string }) =>
    onMap.some((i) => instrumentKey(i) === instrumentKey(hit))

  const addInstrument = (hit: SearchHit) => {
    // Until the sector list arrives the defaults are unknown, and adding then
    // would save a list without them.
    if (!options || isOnMap(hit) || onMap.length >= maxInstruments) return
    const known = [...options.sectors, ...(options.optional_sectors ?? [])].find(
      (s) => instrumentKey(s) === instrumentKey(hit)
    )
    store.setInstruments([
      ...onMap,
      {
        symbol: hit.symbol,
        exchange: hit.exchange,
        label: known?.label ?? hit.symbol,
        color: nextColor(onMap),
      },
    ])
  }

  const removeInstrument = (key: string) => {
    if (!options) return
    setFocusedId(null)
    store.setInstruments(onMap.filter((i) => instrumentKey(i) !== key))
    store.setHidden(store.hidden.filter((k) => k !== key))
  }

  const resetInstruments = () => {
    store.setInstruments(null)
    store.setHidden([])
  }

  const saveImage = async () => {
    if (!captureRef.current) return
    setIsCapturing(true)
    try {
      const background = getComputedStyle(document.body).backgroundColor || '#ffffff'
      const canvas = await html2canvas(captureRef.current, {
        backgroundColor: background,
        scale: 2,
        logging: false,
        ignoreElements: (el) => el.hasAttribute('data-screenshot-ignore'),
        onclone: (doc) => {
          const clone = doc.querySelector<SVGSVGElement>('[data-rotation-map] svg')
          if (svgRef.current && clone) inlineSvgPaint(svgRef.current, clone)
          // The table scrolls on screen; the image shows every row.
          doc
            .querySelectorAll<HTMLElement>('[data-rotation-capture] .overflow-auto')
            .forEach((n) => {
              n.style.overflow = 'visible'
              n.style.maxHeight = 'none'
            })
          doc
            .querySelectorAll<HTMLElement>('[data-rotation-capture] [data-capture-unbound]')
            .forEach((n) => {
              n.style.maxHeight = 'none'
            })
        },
      })
      canvas.toBlob(
        (blob) => {
          if (!blob) return
          const url = URL.createObjectURL(blob)
          const link = document.createElement('a')
          link.download = `Sector_Rotation_${store.benchmark}_${store.timeframe}_${
            result?.as_of ?? new Date().toISOString().slice(0, 10)
          }.png`
          link.href = url
          document.body.appendChild(link)
          link.click()
          document.body.removeChild(link)
          URL.revokeObjectURL(url)
          showToast.success('Sector rotation image saved')
        },
        'image/png',
        1.0
      )
    } catch {
      showToast.error('The image could not be saved. Try again after the map finishes loading.')
    } finally {
      setIsCapturing(false)
    }
  }

  // The tail and the data source sit beside the benchmark from md, and below the ranking on
  // phones, each full width.
  const sourceFields = (
    <>
      <div className="min-w-0 space-y-1.5 max-md:basis-full">
        <Label htmlFor="rotation-tail" className={MICRO}>
          Tail: {tail} {isWeekly ? 'weeks' : 'days'}
        </Label>
        <input
          id="rotation-tail"
          type="range"
          min={0}
          max={TAIL_STEPS.length - 1}
          step={1}
          value={tailStep}
          onChange={(e) => store.setTailStep(Number(e.target.value))}
          className="accent-brand block h-11 w-full md:h-8 md:w-40"
        />
      </div>
      <div className="min-w-0 space-y-1.5 max-md:basis-full">
        <Label className={MICRO}>Data source</Label>
        <Select value={store.source} onValueChange={(v) => store.setSource(v as 'db' | 'api')}>
          <SelectTrigger className={cn(SELECT_FIELD_SM, 'md:w-40')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="api">Broker API</SelectItem>
            <SelectItem value="db">Historify (local)</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <p className="text-text-2 text-xs leading-4 md:pb-2">
        {isFetching
          ? 'Loading history...'
          : store.source === 'api'
            ? 'Broker history needs an active broker login.'
            : 'Historify works without a broker login.'}
      </p>
    </>
  )

  const searchBand = (
    <div className={cn('flex flex-wrap items-center gap-2 border-b border-line py-3', INSET, RULE)}>
      <div className="min-w-72 flex-1 max-md:min-w-full">
        <InstrumentSearch
          exchanges={options?.exchanges ?? FALLBACK_EXCHANGES}
          isOnMap={isOnMap}
          onAdd={addInstrument}
          disabled={!options || onMap.length >= maxInstruments}
        />
      </div>
      <span className="text-text-2 font-mono text-xs tabular-nums">
        {onMap.length} of {maxInstruments} symbols
      </span>
      {store.instruments !== null && (
        <Button variant="ghost" size="sm" className="max-md:h-11" onClick={resetInstruments}>
          Reset to sectors
        </Button>
      )}
    </div>
  )

  return (
    <ToolPage>
      <ToolHeader
        title="Sector Rotation"
        description="Which sectors and stocks are leading the benchmark, which are fading, and which are turning up."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5 max-md:h-11"
              onClick={saveImage}
              disabled={isCapturing || entries.length === 0}
            >
              <Camera aria-hidden="true" className="size-3.5" />
              {isCapturing ? 'Saving...' : 'Save image'}
            </Button>
            <MethodologyDialog />
          </>
        }
      />

      {/* What the map is drawn from: every change here is a new request, except the tail. */}
      <div className={cn(FIELD_BAND, INSET, RULE)}>
        {/* Phones: benchmark and timeframe side by side, the map straight after. */}
        <div className="min-w-0 space-y-1.5 max-md:flex-1 max-md:basis-36">
          <Label className={MICRO}>Benchmark</Label>
          <Select value={store.benchmark} onValueChange={store.setBenchmark}>
            <SelectTrigger className={cn(SELECT_FIELD_SM, 'md:w-40')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(options?.benchmarks ?? [{ symbol: 'NIFTY', label: 'Nifty 50', exchange: '' }]).map(
                (b) => (
                  <SelectItem key={b.symbol} value={b.symbol}>
                    {b.label}
                  </SelectItem>
                )
              )}
            </SelectContent>
          </Select>
        </div>
        <div className="min-w-0 space-y-1.5 max-md:flex-1 max-md:basis-36">
          <Label className={MICRO}>Timeframe</Label>
          <Select
            value={store.timeframe}
            onValueChange={(v) => store.setTimeframe(v as 'daily' | 'weekly')}
          >
            <SelectTrigger className={cn(SELECT_FIELD_SM, 'md:w-32')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="daily">Daily</SelectItem>
              <SelectItem value="weekly">Weekly</SelectItem>
            </SelectContent>
          </Select>
        </div>
        {!phone && sourceFields}
      </div>

      {!phone && searchBand}

      {(error || !apiKey) && (
        <div className="flex flex-col gap-2 p-3 xl:p-4">
          {error && (
            <Notice tone="loss">
              <CircleAlert aria-hidden="true" />
              <div>{errorMessage(error)}</div>
            </Notice>
          )}

          {!apiKey && (
            <Notice tone="neutral">
              <Info aria-hidden="true" />
              <div className="text-text-2">
                Generate an API key on the API Key page to load the sector map.
              </div>
            </Notice>
          )}
        </div>
      )}

      <div ref={captureRef} data-rotation-capture className="bg-surface">
        <div
          className={cn(
            'grid grid-cols-1 border-b border-line max-lg:divide-y lg:grid-cols-[minmax(0,1fr)_420px] lg:divide-x divide-line *:[--tw-border-style:var(--rule-style)]',
            RULE
          )}
        >
          <div className="min-w-0">
            {/* The map's header: what it shows, as of when, and the zoom. The zoom sits here
                rather than over the map, so it never covers a trail or a label. */}
            <div
              className={cn(
                'flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line py-2 text-sm',
                INSET,
                RULE
              )}
            >
              <span className="text-foreground min-w-0 flex-1 basis-64 font-medium">
                Sector Rotation vs {benchmarkLabel}, {isWeekly ? 'weekly' : 'daily'}, tail {tail}{' '}
                {isWeekly ? 'weeks' : 'days'}
              </span>
              <span className="text-text-3 font-mono text-xs">
                {result?.as_of ? `As of ${result.as_of}` : ''}
              </span>
              <div className="ml-auto flex gap-1" data-screenshot-ignore>
                <Button
                  size="icon-xs"
                  variant="outline"
                  className="max-md:size-11"
                  aria-label="Zoom in"
                  disabled={zoomStep === ZOOM_STEPS.length - 1}
                  onClick={() => store.setZoomStep(Math.min(zoomStep + 1, ZOOM_STEPS.length - 1))}
                >
                  <Plus aria-hidden="true" className="size-4" />
                </Button>
                <Button
                  size="icon-xs"
                  variant="outline"
                  className="max-md:size-11"
                  aria-label="Zoom out"
                  disabled={zoomStep === 0}
                  onClick={() => store.setZoomStep(Math.max(zoomStep - 1, 0))}
                >
                  <Minus aria-hidden="true" className="size-4" />
                </Button>
                <Button
                  size="icon-xs"
                  variant="outline"
                  className="max-md:size-11"
                  aria-label="Reset zoom"
                  onClick={() => store.setZoomStep(0)}
                >
                  <RotateCcw aria-hidden="true" className="size-4" />
                </Button>
              </div>
            </div>
            <div className="p-3 xl:p-4" data-rotation-map>
              {isEmptyMap ? (
                <div className="text-text-2 grid aspect-[16/10] w-full place-items-center rounded-md border border-grid p-6 text-center text-sm">
                  No symbols on the map. Search above to add one, or use Reset to sectors.
                </div>
              ) : isPending && apiKey ? (
                <div className="text-text-2 grid aspect-[16/10] w-full place-items-center rounded-md border border-grid text-sm">
                  Loading history...
                </div>
              ) : (
                <RotationMap
                  entries={visibleEntries}
                  tail={tail}
                  zoom={ZOOM_STEPS[zoomStep]}
                  focusedId={activeFocus}
                  onFocus={setFocusedId}
                  svgRef={svgRef}
                />
              )}
            </div>
          </div>

          <div
            className="flex min-h-0 flex-col lg:max-h-[calc((100vw-2rem)*0.4)]"
            data-capture-unbound
          >
            <RankingTable
              entries={entries}
              hidden={hidden}
              barsLabel={isWeekly ? 'Weeks' : 'Days'}
              focusedId={activeFocus}
              onToggle={store.toggleHidden}
              onShowAll={() => store.setHidden([])}
              onHideAll={() => store.setHidden(entries.map(instrumentKey))}
              onRemove={removeInstrument}
              onFocus={setFocusedId}
            />
          </div>
        </div>
      </div>

      {phone && (
        <>
          <div className={cn(FIELD_BAND, INSET, RULE)}>{sourceFields}</div>
          {searchBand}
        </>
      )}

      {unavailable.length > 0 && (
        <section className={cn('border-b border-line py-3', INSET, RULE)}>
          <p className="text-foreground text-sm leading-5 font-medium">Not on the map</p>
          {unavailable.map((u) => (
            <div key={instrumentKey(u)} className="flex items-start justify-between gap-2 pt-1">
              <p className="text-text-2 text-sm leading-5">
                <span className="text-foreground">{u.label}</span>: {u.reason}
              </p>
              {/* Removing a symbol from the list is destructive: danger-outline. */}
              <Button
                variant="danger-outline"
                size="xs"
                className="shrink-0 max-md:h-11"
                onClick={() => removeInstrument(instrumentKey(u))}
              >
                Remove
              </Button>
            </div>
          ))}
        </section>
      )}

      <p className="text-text-3 px-3 py-4 text-center text-xs leading-4">
        A descriptive view of relative strength for analysis only. It is not investment advice.
      </p>
    </ToolPage>
  )
}

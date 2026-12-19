import type { CSSProperties } from 'react'
import { cn } from '@/lib/utils'

/*
 * The pictures on the Profile Theme tab's tiles (decision 43): a chart in each
 * Theme Mode, the app's controls in each Accent Color, the frame in each
 * Navigation style. They are decoration beside the tile's own words, so they
 * are hidden from assistive tech and take no pointer events; the tile button
 * keeps its role, name and handler.
 *
 * Drawn from theme tokens only. Text is drawn as bars, so a picture carries no
 * words, symbol or market of its own.
 */

// Lines that draw the current look turn dashed in Analyzer, like the page's.
const RULE = '[--tw-border-style:var(--rule-style)]'

/*
 * The Theme Mode chart is drawn in the look its tile offers, not the look on
 * screen. Dark is the real dark tokens: `.dark` on the picture's root redefines
 * them for its subtree. Light has no class of its own below <html>, so on a
 * dark or Analyzer page its grounds and text come from the ink pair, which is
 * near white and near black there.
 */
const CHART_LOOKS = {
  light: {
    root: 'bg-surface border-line dark:bg-ink dark:border-on-ink/15',
    rule: 'border-line dark:border-on-ink/10',
    strong: 'bg-foreground dark:bg-on-ink',
    weak: 'bg-text-3 dark:bg-on-ink/45',
    faint: 'bg-text-3/50 dark:bg-on-ink/25',
    chip: 'bg-pressed dark:bg-on-ink/10',
    plate: 'bg-ink dark:bg-on-ink',
    avatar: 'bg-ink text-on-ink dark:bg-on-ink dark:text-ink',
  },
  dark: {
    root: 'dark bg-surface border-line',
    rule: 'border-line',
    strong: 'bg-foreground',
    weak: 'bg-text-3',
    faint: 'bg-text-3/50',
    chip: 'bg-pressed',
    plate: 'bg-ink',
    avatar: 'bg-ink text-on-ink',
  },
} as const

// A morning dip and a steady climb, as the boards draw it.
const CLOSES = [
  62, 57, 52, 55, 48, 44, 47, 41, 38, 43, 40, 46, 51, 48, 54, 59, 56, 62, 67, 63, 69, 74, 71, 78,
]
const WICKS = [3, 2, 4, 2, 3, 2, 4, 2, 3, 2, 3, 4, 2, 3, 2, 4, 3, 2, 3, 2, 4, 2, 3, 3]
const VOLUMES = [
  45, 60, 75, 40, 85, 70, 50, 95, 80, 55, 40, 65, 70, 45, 60, 75, 40, 55, 70, 45, 65, 80, 50, 90,
]

interface Candle {
  id: string
  up: boolean
  slot: CSSProperties
  wick: CSSProperties
  body: CSSProperties
  volume: CSSProperties
}

function buildCandles(): { candles: Candle[]; last: CSSProperties } {
  const opens = CLOSES.map((close, i) => (i === 0 ? close + 4 : CLOSES[i - 1]))
  const highs = CLOSES.map((close, i) => Math.max(close, opens[i]) + WICKS[i])
  const lows = CLOSES.map((close, i) => Math.min(close, opens[i]) - WICKS[(i + 3) % WICKS.length])
  const top = Math.max(...highs)
  const bottom = Math.min(...lows)
  // Prices use the plot from 22% to 96% of its height; volume sits under them.
  const at = (price: number) => 22 + ((price - bottom) / (top - bottom)) * 74
  const width = 100 / CLOSES.length
  const candles = CLOSES.map((close, i) => {
    const open = opens[i]
    const low = Math.min(close, open)
    const high = Math.max(close, open)
    return {
      id: `candle-${i}`,
      up: close >= open,
      slot: { left: `${i * width}%`, width: `${width}%` },
      wick: { bottom: `${at(lows[i])}%`, height: `${at(highs[i]) - at(lows[i])}%` },
      body: { bottom: `${at(low)}%`, height: `${Math.max(at(high) - at(low), 2)}%` },
      volume: { height: `${VOLUMES[i] * 0.18}%` },
    }
  })
  return { candles, last: { bottom: `${at(CLOSES[CLOSES.length - 1])}%` } }
}

const { candles: CANDLES, last: LAST_PRICE } = buildCandles()
const TIMEFRAMES = ['tf-1', 'tf-2', 'tf-3', 'tf-4']
const AXIS = ['axis-1', 'axis-2', 'axis-3', 'axis-4']
const TIMES = ['time-1', 'time-2', 'time-3', 'time-4']

/** A chart screen in the Light or Dark look, whichever look is on screen. */
export function ChartMiniature({ look, initial }: { look: 'light' | 'dark'; initial?: string }) {
  const c = CHART_LOOKS[look]
  return (
    <div
      aria-hidden="true"
      className={cn(
        'pointer-events-none flex h-32 flex-col overflow-hidden rounded-md border select-none md:h-40',
        c.root
      )}
    >
      <div className={cn('flex h-5 shrink-0 items-center gap-1.5 border-b px-1.5', c.rule)}>
        <span className={cn('h-1.5 w-9 rounded-full', c.strong)} />
        <span className={cn('h-1 w-4 rounded-full', c.weak)} />
        <span className="flex items-center gap-1">
          {TIMEFRAMES.map((id, i) => (
            <span key={id} className={cn('rounded-[2px] p-0.5', i === 1 && c.chip)}>
              <span className={cn('block h-1 w-2 rounded-full', i === 1 ? c.strong : c.weak)} />
            </span>
          ))}
        </span>
        <span className={cn('ml-auto h-2.5 w-5 rounded-[2px]', c.plate)} />
        <span
          className={cn(
            'flex size-3.5 items-center justify-center rounded-full text-[8px] leading-none font-semibold',
            c.avatar
          )}
        >
          {initial}
        </span>
      </div>
      <div className="flex shrink-0 items-center gap-1 px-1.5 pt-1.5">
        <span className={cn('h-1 w-10 rounded-full', c.strong)} />
        <span className="h-1 w-6 rounded-full bg-profit" />
        <span className={cn('h-1 w-16 rounded-full', c.weak)} />
      </div>
      <div className="relative min-h-0 flex-1">
        <div className="absolute inset-y-1 right-9 left-1.5">
          {CANDLES.map((candle) => (
            <div key={candle.id} className="absolute inset-y-0" style={candle.slot}>
              <div
                className={cn(
                  'absolute left-1/2 w-px -translate-x-1/2',
                  candle.up ? 'bg-profit' : 'bg-loss'
                )}
                style={candle.wick}
              />
              <div
                className={cn(
                  'absolute inset-x-[24%] rounded-[1px]',
                  candle.up ? 'bg-profit' : 'bg-loss'
                )}
                style={candle.body}
              />
              <div
                className={cn(
                  'absolute inset-x-[22%] bottom-0',
                  candle.up ? 'bg-profit/30' : 'bg-loss/30'
                )}
                style={candle.volume}
              />
            </div>
          ))}
          <div
            className="absolute inset-x-0 border-t border-dashed border-profit/70"
            style={LAST_PRICE}
          />
        </div>
        <div
          className={cn(
            'absolute inset-y-1 right-0 flex w-8 flex-col items-start justify-around border-l pl-1',
            c.rule
          )}
        >
          {AXIS.map((id) => (
            <span key={id} className={cn('h-1 w-5 rounded-full', c.faint)} />
          ))}
          <span
            className="absolute inset-x-0 h-2.5 translate-y-1/2 rounded-r-[2px] bg-profit"
            style={LAST_PRICE}
          />
        </div>
      </div>
      <div className={cn('flex h-3 shrink-0 items-center justify-around border-t pr-8', c.rule)}>
        {TIMES.map((id) => (
          <span key={id} className={cn('h-1 w-3 rounded-full', c.faint)} />
        ))}
      </div>
    </div>
  )
}

const RAIL_ICONS = ['icon-1', 'icon-2', 'icon-3', 'icon-4']
const TABS = ['tab-1', 'tab-2', 'tab-3']

/**
 * The app's own controls in the look on screen, with the accent parts in the
 * tile's accent. `swatch` is the background class that draws that accent.
 */
export function AccentMiniature({ swatch }: { swatch: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'pointer-events-none flex h-20 overflow-hidden rounded-md border border-line bg-surface select-none md:h-24',
        RULE
      )}
    >
      <div
        className={cn(
          'flex w-6 shrink-0 flex-col items-center gap-2 border-r border-line bg-canvas py-2',
          RULE
        )}
      >
        {RAIL_ICONS.map((id, i) => (
          <span key={id} className="relative flex w-full justify-center">
            {i === 1 && <span className={cn('absolute inset-y-0 left-0 w-0.5', swatch)} />}
            <span
              className={cn('size-2.5 rounded-[2px]', i === 1 ? 'bg-text-2' : 'bg-text-3/50')}
            />
          </span>
        ))}
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div
          className={cn('flex h-5 shrink-0 items-stretch gap-2 border-b border-line px-2', RULE)}
        >
          {TABS.map((id, i) => (
            <span key={id} className="relative flex items-center">
              <span
                className={cn('h-1 w-6 rounded-full', i === 0 ? 'bg-foreground' : 'bg-text-3')}
              />
              {i === 0 && <span className={cn('absolute inset-x-0 -bottom-px h-0.5', swatch)} />}
            </span>
          ))}
        </div>
        <div className="flex flex-1 flex-col justify-center gap-2.5 px-2">
          <div className="flex items-center gap-1.5">
            <span className="h-1 w-3 rounded-full bg-text-3" />
            <span className={cn('rounded-[3px] p-px', swatch)}>
              <span className="flex h-4 w-10 items-center justify-center rounded-[2px] bg-raised">
                <span className="h-1 w-3 rounded-full bg-foreground" />
              </span>
            </span>
            <span className={cn('ml-auto flex h-3 w-5 justify-end rounded-full p-0.5', swatch)}>
              <span className="size-2 rounded-full bg-surface" />
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className={cn('size-2.5 shrink-0 rounded-[2px]', swatch)} />
            <span className="relative h-2 flex-1">
              <span className="absolute inset-x-0 top-1/2 h-0.5 -translate-y-1/2 rounded-full bg-line" />
              <span
                className={cn(
                  'absolute top-1/2 left-0 h-0.5 w-3/4 -translate-y-1/2 rounded-full',
                  swatch
                )}
              />
              <span className="absolute top-0 left-3/4 size-2 -translate-x-1/2 rounded-full border border-edge bg-surface" />
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}

const RAIL_ROWS = ['row-1', 'row-2', 'row-3', 'row-4', 'row-5', 'row-6']
const NAV_ITEMS = ['nav-1', 'nav-2', 'nav-3', 'nav-4', 'nav-5', 'nav-6']
const TABLE_ROWS = ['line-1', 'line-2', 'line-3', 'line-4', 'line-5']
const COLUMNS = ['col-1', 'col-2', 'col-3', 'col-4']

function TableLines() {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-hidden bg-surface px-2 py-1.5">
      <div className={cn('flex gap-2 border-b border-line pb-1', RULE)}>
        {COLUMNS.map((id) => (
          <span key={id} className="h-1 flex-1">
            <span className="block h-1 w-4 rounded-full bg-foreground" />
          </span>
        ))}
      </div>
      {TABLE_ROWS.map((id) => (
        <div key={id} className="flex items-center gap-2">
          <span className="h-1 w-10 rounded-full bg-text-3/70" />
          <span className="ml-auto h-1 w-3 rounded-full bg-text-3/40" />
          <span className="h-1 w-3 rounded-full bg-text-3/40" />
        </div>
      ))}
    </div>
  )
}

/** The frame with the menu in a side rail or across the top, in the look on screen. */
export function NavStyleMiniature({ style }: { style: 'rail' | 'top' }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'pointer-events-none flex h-20 overflow-hidden rounded-md border border-line bg-canvas select-none md:h-24',
        style === 'top' && 'flex-col',
        RULE
      )}
    >
      {style === 'rail' ? (
        <>
          <div
            className={cn(
              'flex w-9 shrink-0 flex-col gap-1.5 border-r border-line px-1.5 py-1.5',
              RULE
            )}
          >
            <span className="mb-0.5 size-2 rounded-[2px] bg-foreground" />
            {RAIL_ROWS.map((id, i) => (
              <span key={id} className="relative flex items-center">
                {i === 2 && <span className="absolute -left-1.5 h-2 w-0.5 bg-brand" />}
                <span
                  className={cn(
                    'h-1 rounded-full',
                    i === 2 ? 'w-5 bg-foreground' : 'w-4 bg-text-3/60'
                  )}
                />
              </span>
            ))}
          </div>
          <div className="flex min-w-0 flex-1 flex-col">
            <div
              className={cn('flex h-4 shrink-0 items-center gap-1 border-b border-line px-2', RULE)}
            >
              <span className="h-1 w-8 rounded-full bg-foreground" />
              <span className="ml-auto h-1.5 w-3 rounded-[2px] bg-ink" />
              <span className="size-1.5 rounded-full bg-ink" />
            </div>
            <TableLines />
          </div>
        </>
      ) : (
        <>
          <div
            className={cn('flex h-4 shrink-0 items-center gap-1.5 border-b border-line px-2', RULE)}
          >
            <span className="size-2 rounded-[2px] bg-foreground" />
            {NAV_ITEMS.map((id, i) => (
              <span key={id} className="relative flex h-full items-center">
                <span
                  className={cn('h-1 w-3 rounded-full', i === 1 ? 'bg-foreground' : 'bg-text-3/60')}
                />
                {i === 1 && <span className="absolute inset-x-0 -bottom-px h-0.5 bg-brand" />}
              </span>
            ))}
            <span className="ml-auto h-1.5 w-3 rounded-[2px] bg-ink" />
            <span className="size-1.5 rounded-full bg-ink" />
          </div>
          <div className="flex h-3.5 shrink-0 items-center px-2">
            <span className="h-1 w-8 rounded-full bg-foreground" />
          </div>
          <TableLines />
        </>
      )}
    </div>
  )
}

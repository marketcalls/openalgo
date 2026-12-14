/**
 * A chart drawn by `@openuidev/dashboard-library`, themed to OpenAlgo's tokens.
 *
 * Loaded lazily by DataViewCard, so the library and its chart engine ship in a
 * chunk of their own that only a data view downloads.
 */

import { library, ThemeProvider, type ThemeProviderProps } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { returnColors } from '@/lib/trading/returnTone'

type DashboardTheme = NonNullable<ThemeProviderProps['lightTheme']>

const token = (name: string) => `var(--${name})`
const MUTED = token('muted-foreground')

/**
 * The library's tokens that carry meaning, mapped onto ours; the rest keep its defaults.
 *
 * Up and down are the price charts' own pair, so a gain reads in the same green
 * here as on every candle and in the market cards beside it.
 */
export function dashboardTheme(dark: boolean): DashboardTheme {
  const { up, down } = returnColors(dark)
  return {
    page: token('card'),
    surface: token('card'),
    border: token('border'),
    grid: token('border'),
    ink: token('foreground'),
    inkSecondary: MUTED,
    inkMuted: MUTED,
    series1: token('chart-1'),
    series2: token('chart-2'),
    series3: token('chart-3'),
    series4: token('chart-4'),
    series5: token('chart-5'),
    series6: MUTED,
    series7: MUTED,
    series8: MUTED,
    mutedMark: MUTED,
    div1: down,
    div5: MUTED,
    div9: up,
    good: up,
    goodMark: up,
    bad: down,
    badMark: down,
  }
}

const LIGHT = dashboardTheme(false)
const DARK = dashboardTheme(true)

export interface DashboardChartProps {
  /** The chart as OpenUI Lang, from `dashboardMarkup`. */
  markup: string
  /** Called when the library cannot draw the markup, so the card shows its table. */
  onError: () => void
}

export function DashboardChart({ markup, onError }: DashboardChartProps) {
  const mode = useIsDarkTheme() ? 'dark' : 'light'
  return (
    <div className="px-1 pb-2 [&_.openui-dashboard-card]:border-0! [&_.openui-dashboard-card]:shadow-none! [&_.openui-dashboard-card-head]:hidden! [&_.openui-dashboard-dashboard]:p-0!">
      <ThemeProvider mode={mode} lightTheme={LIGHT} darkTheme={DARK}>
        <Renderer
          response={markup}
          library={library}
          onError={(errors) => {
            if (errors.length > 0) onError()
          }}
        />
      </ThemeProvider>
    </div>
  )
}

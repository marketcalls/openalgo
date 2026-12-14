/**
 * A chart drawn by `@openuidev/dashboard-library`, themed to OpenAlgo's tokens.
 *
 * Loaded lazily by DataViewCard, so the library and its chart engine ship in a
 * chunk of their own that only a data view downloads.
 */

import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'

const hsl = (token: string) => `hsl(var(--${token}))`
const MUTED = hsl('muted-foreground')

/** The library's tokens that carry meaning, mapped onto ours; the rest keep its defaults. */
export const DASHBOARD_THEME = {
  page: hsl('card'),
  surface: hsl('card'),
  border: hsl('border'),
  grid: hsl('border'),
  ink: hsl('foreground'),
  inkSecondary: MUTED,
  inkMuted: MUTED,
  series1: 'var(--chart-1)',
  series2: 'var(--chart-2)',
  series3: 'var(--chart-3)',
  series4: 'var(--chart-4)',
  series5: 'var(--chart-5)',
  series6: MUTED,
  series7: MUTED,
  series8: MUTED,
  mutedMark: MUTED,
  div1: hsl('loss'),
  div5: MUTED,
  div9: hsl('profit'),
  good: hsl('profit'),
  goodMark: hsl('profit'),
  bad: hsl('loss'),
  badMark: hsl('loss'),
}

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
      <ThemeProvider mode={mode} lightTheme={DASHBOARD_THEME} darkTheme={DASHBOARD_THEME}>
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

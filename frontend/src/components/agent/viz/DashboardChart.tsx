/**
 * A data view drawn by `@openuidev/dashboard-library` in its own Card and its
 * own palette, on OpenAlgo's surfaces (`DASHBOARD_THEME`).
 *
 * Loaded lazily by DataViewCard, so the library and its chart engine ship in a
 * chunk of their own that only a data view downloads.
 */

import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { type ChartMarks, DASHBOARD_THEME } from '@/lib/agent/dashboardTheme'

export interface DashboardChartProps {
  /** The view as OpenUI Lang, from `dashboardMarkup` or `tableMarkup`. */
  markup: string
  /** Called when the library cannot draw the markup, so the card shows its invalid state. */
  onError: () => void
  /** The chart's own series colours; the library's palette when omitted. */
  marks?: ChartMarks
}

export function DashboardChart({ markup, onError, marks }: DashboardChartProps) {
  const mode = useIsDarkTheme() ? 'dark' : 'light'
  return (
    <div className="[&_.openui-dashboard-dashboard]:p-0!">
      <ThemeProvider
        mode={mode}
        lightTheme={{ ...DASHBOARD_THEME, ...marks?.light }}
        darkTheme={{ ...DASHBOARD_THEME, ...marks?.dark }}
      >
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

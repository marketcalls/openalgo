/**
 * A chart drawn by `@openuidev/dashboard-library`, themed to OpenAlgo's tokens.
 *
 * Loaded lazily by DataViewCard, so the library and its chart engine ship in a
 * chunk of their own that only a data view downloads.
 */

import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { dashboardTheme } from '@/lib/agent/dashboardTheme'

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

/**
 * A data view drawn by `@openuidev/dashboard-library` in its own Card, on
 * OpenAlgo's surfaces with the Intelligent UI chart colours (`dashboardTheme`).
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
  /** The view as OpenUI Lang, from `dashboardMarkup` or `tableMarkup`. */
  markup: string
  /** Called when the library cannot draw the markup, so the card shows its invalid state. */
  onError: () => void
}

export function DashboardChart({ markup, onError }: DashboardChartProps) {
  const mode = useIsDarkTheme() ? 'dark' : 'light'
  return (
    <div className="[&_.openui-dashboard-dashboard]:p-0!">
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

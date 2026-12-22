/**
 * A view rooted at `Dashboard`, drawn by the dashboard library under its own
 * `ThemeProvider` on OpenAlgo's surfaces (`DASHBOARD_THEME`).
 *
 * Loaded lazily by OpenUiViz, so a chat of `Col` views never fetches the
 * dashboard library.
 */

import { ThemeProvider } from '@openuidev/dashboard-library'
import { DASHBOARD_THEME } from '@/lib/agent/dashboardTheme'
import { buildDashboardLibrary } from '@/lib/agent/dashboardViews'
import { programReader } from '@/lib/agent/writtenFigures'
import { cn } from '@/lib/utils'
import { VIEW_RENDERERS } from './viewComponents'
import { ViewStage, type ViewStageProps, viewLibrary } from './viewStage'

/** The library views rooted at `Dashboard` are drawn with in the browser. */
export const dashboardViewLibrary = buildDashboardLibrary(VIEW_RENDERERS)

const DASHBOARD_VIEW = viewLibrary(dashboardViewLibrary, programReader(dashboardViewLibrary))

const FRAME = cn(
  // The Intelligent UI theme around a view sets Inter, which the app does not ship.
  'font-sans [--openui-intelligent-font:var(--font-sans)]',
  // A dashboard in a message sits on the message's own edge, as a data view does.
  '[&_.openui-dashboard-dashboard]:p-0!',
  // @openuidev/dashboard-library 1.1.1 lays the rows of Dumbbell, Intervals and
  // Distribution out with fixed label and value columns, so on a phone their track
  // shrinks to nothing; they scroll at a readable width instead.
  '[&_.openui-dashboard-rowchart]:overflow-x-auto [&_.openui-dashboard-rowchart>div:not(.openui-dashboard-sr-only)]:min-w-[26rem]'
)

export function DashboardStage({ mode, ...stage }: ViewStageProps & { mode: 'light' | 'dark' }) {
  return (
    <ThemeProvider mode={mode} lightTheme={DASHBOARD_THEME} darkTheme={DASHBOARD_THEME}>
      <div className={FRAME} data-dashboard-frame="">
        <ViewStage {...stage} drawnWith={DASHBOARD_VIEW} />
      </div>
    </ThemeProvider>
  )
}

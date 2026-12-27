import '@/index.css'
import {
  library as referenceLibrary,
  ThemeProvider as ReferenceTheme,
} from '@openuidev/intelligent-ui-library'
import {
  library as dashboardLibrary,
  ThemeProvider as DashboardTheme,
} from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { DataViewCard } from '@/components/agent/viz/DataViewCard'
import { OpenUiViz } from '@/components/agent/viz/OpenUiViz'
import { readDataView } from '@/lib/agent/dataView'
import { cardHead, chartMarkup, tableMarkup } from '@/lib/agent/dataViewParts'
import { useThemeStore } from '@/stores/themeStore'
import { CHART_CASES, type ParityCase } from './cases'
import { DASHBOARD_CASES, type DashboardCase } from './dashboardCases'
import { ROW_CHART_CASES, VIEW_DASHBOARD_CASES, type ViewDashboardCase } from './viewDashboardCases'

type Mode = 'light' | 'dark' | 'analyzer'

const params = new URLSearchParams(window.location.search)
const mode = (params.get('mode') ?? 'light') as Mode
const only = params.get('case')
const SETS = ['dashboard', 'views', 'narrow', 'rows']
const set = SETS.includes(params.get('set') ?? '') ? params.get('set') : 'chart'
const width = Number(params.get('width') ?? 336)
const dark = mode !== 'light'

document.documentElement.classList.remove('dark', 'analyzer')
if (mode === 'dark') document.documentElement.classList.add('dark')
if (mode === 'analyzer') document.documentElement.classList.add('analyzer')
useThemeStore.setState({ mode: dark ? 'dark' : 'light', appMode: mode === 'analyzer' ? 'analyzer' : 'live' })

const PANEL = { width: 560, padding: 16 } as const

function Reference({ markup }: { markup: string }) {
  return (
    <ReferenceTheme mode={dark ? 'dark' : 'light'}>
      <div style={{ ...PANEL, background: 'var(--openui-foreground)' }}>
        <Renderer response={markup} library={referenceLibrary} />
      </div>
    </ReferenceTheme>
  )
}

function OpenAlgo({ markup }: { markup: string }) {
  return (
    <div className="bg-card text-card-foreground" style={PANEL}>
      <OpenUiViz markup={markup} className="my-0" />
    </div>
  )
}

function Pair({ item }: { item: ParityCase }) {
  return (
    <section data-case={item.name} data-same={item.same} style={{ marginBottom: 24 }}>
      <h2 className="text-foreground" style={{ font: '600 13px system-ui', margin: '0 0 8px' }}>
        {item.name}
      </h2>
      <div style={{ display: 'flex', gap: 24, alignItems: 'flex-start' }}>
        <div data-side="reference">
          <Reference markup={item.markup} />
        </div>
        <div data-side="openalgo">
          <OpenAlgo markup={item.markup} />
        </div>
      </div>
    </section>
  )
}

function DashboardReference({ item }: { item: DashboardCase }) {
  const view = readDataView(item.frame)
  if (!view) return null
  const head = cardHead(view, item.title)
  const markup = view.chart ? chartMarkup(view.chart, false, head) : tableMarkup(view.table, head)
  return (
    <DashboardTheme mode={dark ? 'dark' : 'light'}>
      <div style={PANEL}>
        <Renderer response={markup} library={dashboardLibrary} />
      </div>
    </DashboardTheme>
  )
}

function DashboardPair({ item }: { item: DashboardCase }) {
  return (
    <section data-case={item.name} style={{ marginBottom: 24 }}>
      <h2 className="text-foreground" style={{ font: '600 13px system-ui', margin: '0 0 8px' }}>
        {item.name}
      </h2>
      <div style={{ display: 'flex', gap: 24, alignItems: 'flex-start' }}>
        <div data-side="reference">
          <DashboardReference item={item} />
        </div>
        <div data-side="openalgo" className="bg-background" style={PANEL}>
          <DataViewCard spec={item.frame} title={item.title} source="Data: r1-pos" className="my-0" />
        </div>
      </div>
    </section>
  )
}

function ViewDashboardPair({ item }: { item: ViewDashboardCase }) {
  return (
    <section data-case={item.name} style={{ marginBottom: 24 }}>
      <h2 className="text-foreground" style={{ font: '600 13px system-ui', margin: '0 0 8px' }}>
        {item.name}
      </h2>
      <div style={{ display: 'flex', gap: 24, alignItems: 'flex-start' }}>
        <div data-side="reference">
          <DashboardTheme mode={dark ? 'dark' : 'light'}>
            <div style={PANEL}>
              <Renderer response={item.markup} library={dashboardLibrary} />
            </div>
          </DashboardTheme>
        </div>
        <div data-side="openalgo">
          <OpenAlgo markup={item.markup} />
        </div>
      </div>
    </section>
  )
}

/** One view as a message of the given width draws it, beside no reference. */
function Narrow({ item }: { item: ViewDashboardCase }) {
  return (
    <section data-case={item.name} className="bg-card text-card-foreground" style={{ width }}>
      <OpenUiViz markup={item.markup} className="my-0" />
    </section>
  )
}

/** One row chart as the library ships it beside the same view, both in a card of the given width. */
function RowPair({ item }: { item: ViewDashboardCase }) {
  return (
    <section data-case={item.name} style={{ display: 'flex', gap: 24, marginBottom: 24 }}>
      <div
        data-side="reference"
        className="[&_.openui-dashboard-dashboard]:p-0!"
        style={{ width, flex: 'none' }}
      >
        <DashboardTheme mode={dark ? 'dark' : 'light'}>
          <Renderer response={item.markup} library={dashboardLibrary} />
        </DashboardTheme>
      </div>
      <div data-side="openalgo" style={{ width, flex: 'none' }}>
        <OpenUiViz markup={item.markup} className="my-0" />
      </div>
    </section>
  )
}

const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
const cases = CHART_CASES.filter((item) => !only || item.name === only)
const dashboards = DASHBOARD_CASES.filter((item) => !only || item.name === only)
const views = VIEW_DASHBOARD_CASES.filter((item) => !only || item.name === only)

const root = document.getElementById('root')
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <main className="bg-background" style={{ padding: 24 }} data-mode={mode}>
          {set === 'chart' ? cases.map((item) => <Pair key={item.name} item={item} />) : null}
          {set === 'dashboard'
            ? dashboards.map((item) => <DashboardPair key={item.name} item={item} />)
            : null}
          {set === 'narrow' ? (
            <>
              {[...ROW_CHART_CASES, VIEW_DASHBOARD_CASES[0]].map((item) => (
                <Narrow key={item.name} item={item} />
              ))}
              <section data-case="data-card" style={{ width }}>
                <DataViewCard
                  spec={DASHBOARD_CASES[0].frame}
                  title={DASHBOARD_CASES[0].title}
                  source="Data: r1-pos"
                  className="my-0"
                />
              </section>
            </>
          ) : null}
          {set === 'rows'
            ? ROW_CHART_CASES.map((item) => <RowPair key={item.name} item={item} />)
            : null}
          {set === 'views'
            ? views.map((item) => <ViewDashboardPair key={item.name} item={item} />)
            : null}
        </main>
      </QueryClientProvider>
    </StrictMode>
  )
}

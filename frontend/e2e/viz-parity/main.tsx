import '@/index.css'
import {
  library as referenceLibrary,
  ThemeProvider as ReferenceTheme,
} from '@openuidev/intelligent-ui-library'
import { Renderer } from '@openuidev/react-lang'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { OpenUiViz } from '@/components/agent/viz/OpenUiViz'
import { useThemeStore } from '@/stores/themeStore'
import { CHART_CASES, type ParityCase } from './cases'

type Mode = 'light' | 'dark' | 'analyzer'

const params = new URLSearchParams(window.location.search)
const mode = (params.get('mode') ?? 'light') as Mode
const only = params.get('case')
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

const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
const cases = CHART_CASES.filter((item) => !only || item.name === only)

const root = document.getElementById('root')
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <main className="bg-background" style={{ padding: 24 }} data-mode={mode}>
          {cases.map((item) => (
            <Pair key={item.name} item={item} />
          ))}
        </main>
      </QueryClientProvider>
    </StrictMode>
  )
}

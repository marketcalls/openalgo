/**
 * Agent settings as a list of sections beside the open one: each section has
 * its own address, the list says which is open, and an address that names no
 * section opens the first.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { CONFIG_SECTIONS } from '@/components/agent/config/sections'
import AgentConfig from './AgentConfig'

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => [],
  getChatGptStatus: async () => {
    throw new Error('Not Found')
  },
  getVoiceConfig: async () => ({ data: {} }),
  getWebSearchConfig: async () => ({ data: {} }),
}))

vi.mock('@/components/layout/Navbar', () => ({ Navbar: () => null }))

function stub(text: string) {
  return () => <p>{text}</p>
}

vi.mock('@/components/agent/config/RegisteredModelsTable', () => ({
  RegisteredModelsTable: stub('models table'),
}))
vi.mock('@/components/agent/config/ProviderCatalogPanel', () => ({
  ProviderCatalogPanel: stub('provider catalogue'),
}))
vi.mock('@/components/agent/config/ChatGptSubscriptionPanel', () => ({
  ChatGptSubscriptionPanel: stub('chatgpt panel'),
}))
vi.mock('@/components/agent/config/EnginesPanel', () => ({ EngineRows: stub('engine rows') }))
vi.mock('@/components/agent/config/BackupModelRow', () => ({ BackupModelRow: stub('backup row') }))
vi.mock('@/components/agent/config/QuickModelRow', () => ({ QuickModelRow: stub('quick row') }))
vi.mock('@/components/agent/config/MemoryNoticeRow', () => ({
  MemoryNoticeRow: stub('memory row'),
}))
vi.mock('@/components/agent/config/ShowUsageRow', () => ({ ShowUsageRow: stub('usage row') }))
vi.mock('@/components/agent/config/SpendLimitRow', () => ({ SpendLimitRow: stub('spend row') }))
vi.mock('@/components/agent/config/TradingRow', () => ({ TradingRow: stub('trading row') }))
vi.mock('@/components/agent/config/ChatAppsGroup', () => ({ ChatAppsGroup: stub('chat apps') }))
vi.mock('@/components/agent/config/McpPanel', () => ({ McpPanel: stub('connectors') }))

function Address() {
  return <output aria-label="address">{useLocation().pathname}</output>
}

function open(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/agent/config/:section?"
            element={
              <>
                <AgentConfig />
                <Address />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function sectionList() {
  return screen.getByRole('navigation', { name: 'Settings sections' })
}

describe('AgentConfig', () => {
  it('lists every section and opens Models first, its table shown without a click', async () => {
    open('/agent/config')

    const links = within(sectionList()).getAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual(
      CONFIG_SECTIONS.map((section) => `/agent/config/${section.slug}`)
    )
    expect(within(sectionList()).getByRole('link', { current: 'page' })).toHaveTextContent(
      /^Models/
    )
    expect(await screen.findByRole('heading', { name: 'Your models' })).toBeInTheDocument()
    expect(screen.getByText('models table')).toBeInTheDocument()
    expect(screen.getByText('provider catalogue')).toBeInTheDocument()
  })

  it('describes Engines without naming the engines one system happens to offer', () => {
    open('/agent/config')

    expect(within(sectionList()).getByRole('link', { name: /^Engines/ })).toHaveTextContent(
      /^EnginesCoding agents and a backup$/
    )
  })

  it('opens a section from the list at its own address', async () => {
    open('/agent/config')

    await userEvent.click(within(sectionList()).getByRole('link', { name: /^Engines/ }))

    expect(screen.getByLabelText('address')).toHaveTextContent('/agent/config/engines')
    expect(within(sectionList()).getByRole('link', { current: 'page' })).toHaveTextContent(
      /^Engines/
    )
    expect(screen.getByText('engine rows')).toBeInTheDocument()
    expect(screen.getByText('backup row')).toBeInTheDocument()
    expect(screen.queryByText('models table')).not.toBeInTheDocument()
  })

  it('opens a section straight from a link to it', () => {
    open('/agent/config/chat-apps')

    expect(screen.getByText('chat apps')).toBeInTheDocument()
    expect(within(sectionList()).getByRole('link', { current: 'page' })).toHaveTextContent(
      /^Chat apps/
    )
  })

  it('opens Models for an address that names no section', async () => {
    open('/agent/config/nothing')

    expect(await screen.findByLabelText('address')).toHaveTextContent(/^\/agent\/config$/)
    expect(screen.getByText('models table')).toBeInTheDocument()
  })
})

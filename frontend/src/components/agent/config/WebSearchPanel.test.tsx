import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import type * as AgentApi from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { WebSearchPanel } from './WebSearchPanel'

const api = vi.hoisted(() => ({
  getWebSearchConfig: vi.fn(),
  updateWebSearchConfig: vi.fn(),
  setWebSearchKey: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof AgentApi>()),
  ...api,
}))

const serpapi: AgentApi.WebSearchProvider = {
  id: 'serpapi',
  label: 'SerpApi',
  needs_key: true,
  result_kind: 'links',
  tool: 'web_search',
  description: 'Returns links and snippets from Google search results.',
  fetch: false,
  research: false,
  has_api_key: false,
  api_key_fingerprint: null,
  api_key_last_used_at: null,
  ready: false,
}

it('selects SerpApi and saves its key without keeping the key in the form', async () => {
  const defaults: AgentApi.WebSearchDefaults = {
    provider: 'duckduckgo',
    fetch_provider: 'firecrawl',
    fetch_direct: true,
    preferred_sources: [],
    perplexity_model: '',
    max_calls_per_turn: 10,
    daily_cap: 200,
  }
  const initial: AgentApi.WebSearchConfig = {
    ...defaults,
    fetch_ready: true,
    usage: { date: '2026-12-07', count: 0, remaining: 200 },
    providers: [
      { ...serpapi, id: 'duckduckgo', label: 'DuckDuckGo', needs_key: false, ready: true },
      { ...serpapi, id: 'firecrawl', label: 'Firecrawl', fetch: true },
      serpapi,
    ],
  }
  const selected: AgentApi.WebSearchConfig = { ...initial, provider: 'serpapi' }
  api.getWebSearchConfig.mockResolvedValue({ data: initial, defaults })
  api.updateWebSearchConfig.mockResolvedValue(selected)
  api.setWebSearchKey.mockResolvedValue({
    ...selected,
    providers: [
      initial.providers[0],
      initial.providers[1],
      { ...serpapi, has_api_key: true, ready: true, api_key_fingerprint: '...test' },
    ],
  })

  const user = userEvent.setup()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WebSearchPanel />
    </QueryClientProvider>
  )

  await user.click(await screen.findByRole('combobox', { name: 'Search provider' }))
  await user.click(screen.getByRole('option', { name: 'SerpApi (no key stored)' }))
  await user.click(screen.getByRole('button', { name: 'Save settings' }))
  expect(await screen.findByText(/SerpApi is selected but no SerpApi key is stored/)).toBeVisible()
  expect(api.updateWebSearchConfig).toHaveBeenCalledWith(
    expect.objectContaining({ provider: 'serpapi' })
  )

  const key = screen.getByPlaceholderText('Paste the SerpApi key')
  await user.type(key, 'fake-serpapi-key')
  const [saveKey] = screen
    .getAllByRole<HTMLButtonElement>('button', { name: 'Save key' })
    .filter((button) => !button.disabled)
  await user.click(saveKey)

  expect(await screen.findByText('Link searches run on SerpApi.')).toBeVisible()
  expect(api.setWebSearchKey).toHaveBeenCalledWith('serpapi', 'fake-serpapi-key')
  expect(key).toHaveValue('')
})

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { WebSearchConfig, WebSearchProvider } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { DIRECT_FETCH_LABEL, DirectFetchSwitch } from './DirectFetchSwitch'
import { fetchRoutingState } from './settingsStatus'

const api = vi.hoisted(() => ({ updateWebSearchConfig: vi.fn() }))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

function provider(id: WebSearchProvider['id'], ready: boolean): WebSearchProvider {
  return {
    id,
    label: id === 'firecrawl' ? 'Firecrawl' : id === 'tinyfish' ? 'TinyFish' : id,
    needs_key: id !== 'duckduckgo',
    result_kind: 'links',
    tool: 'web_search',
    description: '',
    fetch: id === 'firecrawl' || id === 'tinyfish',
    research: false,
    has_api_key: ready,
    api_key_fingerprint: null,
    api_key_last_used_at: null,
    ready,
  }
}

function config(overrides: Partial<WebSearchConfig> = {}): WebSearchConfig {
  return {
    provider: 'duckduckgo',
    fetch_provider: 'firecrawl',
    fetch_direct: true,
    fetch_ready: true,
    preferred_sources: [],
    perplexity_model: '',
    max_calls_per_turn: 10,
    daily_cap: 200,
    usage: { date: '2026-12-07', count: 0, remaining: 200 },
    providers: [
      provider('duckduckgo', true),
      provider('firecrawl', false),
      provider('tinyfish', false),
    ],
    ...overrides,
  } as WebSearchConfig
}

describe('the direct read switch', () => {
  beforeEach(() => {
    api.updateWebSearchConfig.mockReset()
  })

  it('turns reading from this server off and hands back the saved configuration', async () => {
    const saved = config({ fetch_direct: false, fetch_ready: false })
    api.updateWebSearchConfig.mockResolvedValue(saved)
    const onSaved = vi.fn()
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DirectFetchSwitch enabled onSaved={onSaved} />
      </QueryClientProvider>
    )

    const control = screen.getByRole('switch', { name: DIRECT_FETCH_LABEL })
    expect(control).toBeChecked()
    await user.click(control)

    expect(api.updateWebSearchConfig).toHaveBeenCalledWith({ fetch_direct: false })
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved))
  })

  it('says when the change was not saved', async () => {
    api.updateWebSearchConfig.mockRejectedValue(new Error('Could not reach OpenAlgo'))
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DirectFetchSwitch enabled onSaved={vi.fn()} />
      </QueryClientProvider>
    )

    await user.click(screen.getByRole('switch', { name: DIRECT_FETCH_LABEL }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach OpenAlgo')
  })
})

describe('fetchRoutingState', () => {
  it('reads from this server when there is no key', () => {
    expect(fetchRoutingState(config())).toEqual({
      text:
        'Pages are read from this server. A page that needs a browser to show its text reads ' +
        'better with an Exa, Firecrawl or TinyFish key, which is then tried first.',
      warn: false,
    })
  })

  it('warns when there is no key and reading from this server is off', () => {
    const state = fetchRoutingState(config({ fetch_direct: false, fetch_ready: false }))

    expect(state.warn).toBe(true)
    expect(state.text).toMatch(/^The agent cannot open pages/)
  })

  it('names the keyed provider first and this server after it', () => {
    const keyed = config({
      providers: [provider('firecrawl', true), provider('tinyfish', false)],
    })

    expect(fetchRoutingState(keyed).text).toBe(
      'Pages are opened with Firecrawl, then from this server if that fails.'
    )
    expect(fetchRoutingState({ ...keyed, fetch_direct: false }).text).toBe(
      'Pages are opened with Firecrawl.'
    )
  })

  it('says which keyed provider stands in for a chosen one with no key', () => {
    const standIn = config({
      fetch_provider: 'firecrawl',
      providers: [provider('firecrawl', false), provider('tinyfish', true)],
    })

    expect(fetchRoutingState(standIn).text).toBe(
      'Firecrawl is chosen for opening pages but has no key, so TinyFish is used instead, ' +
        'then from this server if that fails.'
    )
  })
})

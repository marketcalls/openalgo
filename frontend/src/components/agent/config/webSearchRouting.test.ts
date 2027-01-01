import { describe, expect, it } from 'vitest'
import type { WebSearchConfig, WebSearchProvider } from '@/api/agent'
import {
  researchRoutingState,
  searchRoutingState,
  webSearchStatus,
  withoutKey,
} from './settingsStatus'

const LABELS: Record<WebSearchProvider['id'], string> = {
  duckduckgo: 'DuckDuckGo',
  exa: 'Exa',
  firecrawl: 'Firecrawl',
  perplexity: 'Perplexity',
  searchapi: 'SearchApi',
  serpapi: 'SerpApi',
  tavily: 'Tavily',
  tinyfish: 'TinyFish',
}

function config(chosen: WebSearchProvider['id'], keys: WebSearchProvider['id'][]): WebSearchConfig {
  const ids = Object.keys(LABELS) as WebSearchProvider['id'][]
  return {
    provider: chosen,
    fetch_ready: true,
    fetch_direct: false,
    fetch_provider: 'firecrawl',
    providers: ids.map((id) => ({
      id,
      label: LABELS[id],
      needs_key: id !== 'duckduckgo',
      result_kind: id === 'perplexity' ? 'answer' : 'links',
      fetch: ['exa', 'firecrawl', 'tinyfish'].includes(id),
      research: ['exa', 'perplexity'].includes(id),
      ready: id === 'duckduckgo' || keys.includes(id),
    })),
  } as WebSearchConfig
}

describe('searchRoutingState', () => {
  it('says DuckDuckGo when nothing is set up', () => {
    expect(searchRoutingState(config('duckduckgo', []))).toEqual({
      text: 'Link searches run on DuckDuckGo, which needs no key.',
      warn: false,
    })
  })

  it('names the provider whose key replaces DuckDuckGo', () => {
    expect(searchRoutingState(config('duckduckgo', ['exa'])).text).toBe(
      'Link searches run on Exa, because its key is stored. DuckDuckGo answers when no key does.'
    )
    expect(webSearchStatus(config('duckduckgo', ['exa'])).text).toBe('Exa · Reads whole pages')
    expect(searchRoutingState(config('duckduckgo', ['serpapi'])).text).toBe(
      'Link searches run on SerpApi, because its key is stored. DuckDuckGo answers when no key does.'
    )
  })

  it('names the chosen provider before the others', () => {
    expect(searchRoutingState(config('exa', ['exa', 'tavily'])).text).toBe(
      'Link searches run on Exa.'
    )
    expect(searchRoutingState(config('serpapi', ['serpapi', 'tavily'])).text).toBe(
      'Link searches run on SerpApi.'
    )
    expect(searchRoutingState(config('duckduckgo', ['serpapi', 'tavily'])).text).toContain(
      'Link searches run on Tavily'
    )
  })

  it('turns to SearchApi after every other provider with a key', () => {
    expect(searchRoutingState(config('duckduckgo', ['searchapi'])).text).toBe(
      'Link searches run on SearchApi, because its key is stored. DuckDuckGo answers when no key does.'
    )
    expect(searchRoutingState(config('duckduckgo', ['searchapi', 'tinyfish'])).text).toMatch(
      /^Link searches run on TinyFish,/
    )
    expect(searchRoutingState(config('searchapi', ['searchapi', 'tavily'])).text).toBe(
      'Link searches run on SearchApi.'
    )
  })

  it('warns when the chosen provider has no key and names who answers instead', () => {
    expect(searchRoutingState(config('firecrawl', ['exa', 'tavily']))).toEqual({
      text: 'Firecrawl is selected but no Firecrawl key is stored, so link searches run on Tavily.',
      warn: true,
    })
    expect(searchRoutingState(config('exa', [])).text).toMatch(/run on DuckDuckGo\.$/)
  })

  it('names who finds links while Perplexity is chosen', () => {
    expect(searchRoutingState(config('perplexity', ['perplexity', 'exa'])).text).toBe(
      'Link searches run on Exa.'
    )
    expect(webSearchStatus(config('perplexity', ['perplexity'])).text).toMatch(/^Perplexity/)
    expect(webSearchStatus(config('perplexity', ['exa'])).text).toMatch(/^Exa/)
  })
})

describe('researchRoutingState', () => {
  it.each([
    ['duckduckgo', [], 'A written answer with its sources needs an Exa or Perplexity key.'],
    ['duckduckgo', ['exa'], 'Questions are answered with their sources by Exa.'],
    [
      'duckduckgo',
      ['exa', 'perplexity'],
      'Questions are answered with their sources by Perplexity.',
    ],
    ['exa', ['exa', 'perplexity'], 'Questions are answered with their sources by Exa.'],
  ] as const)('with %s chosen and keys for %j', (chosen, keys, text) => {
    expect(researchRoutingState(config(chosen, [...keys])).text).toBe(text)
  })
})

describe('withoutKey', () => {
  const remove = (chosen: WebSearchProvider['id'], keys: WebSearchProvider['id'][]) => {
    const before = config(chosen, keys)
    return withoutKey(before, before.providers.find((entry) => entry.id === 'exa')!)
  }

  it('names who takes over each job', () => {
    expect(remove('duckduckgo', ['exa', 'perplexity', 'tinyfish'])).toBe(
      'Link searches run on TinyFish, because its key is stored. DuckDuckGo answers when no key ' +
        'does. Firecrawl is chosen for opening pages but has no key, so TinyFish is used instead. ' +
        'Questions are answered with their sources by Perplexity.'
    )
  })

  it('says what stops when no other key can do the job', () => {
    const text = remove('duckduckgo', ['exa'])

    expect(text).toMatch(/^Link searches run on DuckDuckGo, which needs no key\. The agent cannot/)
    expect(text).toMatch(/A written answer with its sources needs an Exa or Perplexity key\.$/)
  })
})

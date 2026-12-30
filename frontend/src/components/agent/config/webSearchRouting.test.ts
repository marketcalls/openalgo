import { describe, expect, it } from 'vitest'
import type { WebSearchConfig, WebSearchProvider } from '@/api/agent'
import { researchRoutingState, searchRoutingState, webSearchStatus } from './settingsStatus'

const LABELS: Record<WebSearchProvider['id'], string> = {
  duckduckgo: 'DuckDuckGo',
  exa: 'Exa',
  firecrawl: 'Firecrawl',
  perplexity: 'Perplexity',
  tavily: 'Tavily',
  tinyfish: 'TinyFish',
}

function config(chosen: WebSearchProvider['id'], keys: WebSearchProvider['id'][]): WebSearchConfig {
  const ids = Object.keys(LABELS) as WebSearchProvider['id'][]
  return {
    provider: chosen,
    fetch_ready: true,
    providers: ids.map((id) => ({
      id,
      label: LABELS[id],
      needs_key: id !== 'duckduckgo',
      result_kind: id === 'perplexity' ? 'answer' : 'links',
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
  })

  it('names the chosen provider before the others', () => {
    expect(searchRoutingState(config('exa', ['exa', 'tavily'])).text).toBe(
      'Link searches run on Exa.'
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

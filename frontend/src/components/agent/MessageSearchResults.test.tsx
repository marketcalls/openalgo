import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MessageHit } from '@/api/agent'
import { render, screen } from '@/test/test-utils'
import { MessageSearchResults } from './MessageSearchResults'

const api = vi.hoisted(() => ({ hits: [] as MessageHit[], fails: false }))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  searchMessages: async () => {
    if (api.fails) throw new Error('Search is down')
    return api.hits
  },
}))

beforeEach(() => {
  api.hits = []
  api.fails = false
})

function renderResults() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MessageSearchResults
        query="nifty"
        surface="chat"
        botName={() => 'OpenAlgo'}
        busy={false}
        onOpen={vi.fn()}
      />
    </QueryClientProvider>
  )
}

describe('MessageSearchResults', () => {
  it('says when nothing contains the text', async () => {
    renderResults()

    expect(await screen.findByText('No messages contain "nifty"')).toBeInTheDocument()
  })

  it('says when the search failed', async () => {
    api.fails = true
    renderResults()

    expect(await screen.findByText('Search is down')).toBeInTheDocument()
  })
})

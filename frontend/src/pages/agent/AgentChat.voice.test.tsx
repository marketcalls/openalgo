/**
 * What a spoken question in the Agent chat says back.
 *
 * The page runs a spoken question as an ordinary turn and hands the voice
 * agent only the words to speak. A refused turn has no answer words, only the
 * refusal, and that is what the trader has to hear.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentFrame, AgentStreamRequest } from '@/lib/agent/stream'
import { builtinBot } from '@/test/botFixtures'
import { modelRow } from '@/test/engineFixtures'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import AgentChat from './AgentChat'

const ENGINES_ANSWER_TYPED = 'Engines answer in the Agent chat and the trading panel, for now.'

let replies: AgentFrame[] = []
const spoken: string[] = []

vi.mock('@/lib/agent/stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/stream')>()),
  streamAgentFrames: async (request: AgentStreamRequest) => {
    for (const frame of replies) request.onFrame(frame)
  },
}))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  fetchCSRFToken: async () => 'test-csrf-token',
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => [modelRow({ id: 1, is_default: true })],
  listCatalogModels: async () => ({ available: false, provider: null, data: [] }),
  getSettings: async () => ({ data: { trading_enabled: false, show_usage: false } }),
  getVoiceConfig: async () => ({ data: {} }),
  listConversations: async () => [],
  listBots: async () => ({ bots: [], builtin: builtinBot(), toolkits: [] }),
}))

vi.mock('@/components/agent/VoiceButton', () => ({
  VoiceButton: ({ ask }: { ask: (question: string) => Promise<string> }) => (
    <button
      type="button"
      onClick={async () => {
        spoken.push(await ask('What is gold at?'))
      }}
    >
      Ask by voice
    </button>
  ),
}))

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

beforeEach(() => {
  replies = []
  spoken.length = 0
  localStorage.clear()
})

describe('AgentChat spoken questions', () => {
  it('speaks the answer of a spoken turn', async () => {
    replies = [
      { type: 'token', delta: 'Gold is at 1,34,000.' },
      { type: 'done', reason: 'stop' },
    ]
    wrap(<AgentChat />)

    await userEvent.click(await screen.findByRole('button', { name: 'Ask by voice' }))

    await waitFor(() => expect(spoken).toEqual(['Gold is at 1,34,000.']))
  })

  it('speaks why a spoken turn was refused, as a bot on an engine refuses one', async () => {
    replies = [{ type: 'error', message: ENGINES_ANSWER_TYPED, kind: 'input' }]
    wrap(<AgentChat />)

    await userEvent.click(await screen.findByRole('button', { name: 'Ask by voice' }))

    await waitFor(() => expect(spoken).toEqual([ENGINES_ANSWER_TYPED]))
  })
})

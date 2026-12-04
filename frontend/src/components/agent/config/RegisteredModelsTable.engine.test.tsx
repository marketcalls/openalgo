/**
 * An engine row in the model list never offers to become the default. An
 * engine answers only in the Agent chat, so a default that names one would
 * leave every other surface with nothing to run on; the server refuses it too.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { render, screen } from '@/test/test-utils'
import { RegisteredModelsTable } from './RegisteredModelsTable'

let models: AgentModel[] = []

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  getChatGptStatus: async () => {
    throw new Error('Not Found')
  },
}))

function model(overrides: Partial<AgentModel> = {}): AgentModel {
  return {
    id: 1,
    provider_kind: 'openai',
    model_name: 'gpt-5.4',
    display_name: 'GPT-5.4',
    base_url: null,
    enabled: true,
    is_default: false,
    supports_reasoning: false,
    default_reasoning_effort: 'off',
    supports_vision: false,
    tools_unreliable: false,
    last_tested_at: null,
    last_test_ok: true,
    last_test_error: null,
    has_api_key: true,
    api_key_fingerprint: null,
    api_key_source: null,
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
    ...overrides,
  }
}

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

beforeEach(() => {
  models = []
})

describe('RegisteredModelsTable and engine rows', () => {
  it('keeps the default control off for a ready engine row and on for an API row', async () => {
    models = [
      model(),
      model({
        id: 2,
        provider_kind: 'engine',
        model_name: 'claude_code/default',
        display_name: 'Claude Code: its default model',
        has_api_key: false,
      }),
    ]
    wrap(<RegisteredModelsTable />)

    const engine = await screen.findByRole('radio', {
      name: 'An engine answers only in the Agent chat, so it cannot be the default model',
    })
    expect(engine).toBeDisabled()
    expect(screen.getByRole('radio', { name: 'Make GPT-5.4 the default model' })).toBeEnabled()
  })

  it("says before an engine row's Test runs that it is the safety test and what it costs", async () => {
    models = [
      model(),
      model({
        id: 2,
        provider_kind: 'engine',
        model_name: 'claude_code/default',
        display_name: 'Claude Code: its default model',
        has_api_key: false,
      }),
    ]
    wrap(<RegisteredModelsTable />)

    const tests = await screen.findAllByRole('button', { name: 'Test' })
    expect(tests.map((button) => button.getAttribute('title'))).toEqual([
      'Send one capped completion to OpenAI',
      "Run this engine's safety test: one short request on the account it is signed in to, which can take up to about three minutes",
    ])
  })
})

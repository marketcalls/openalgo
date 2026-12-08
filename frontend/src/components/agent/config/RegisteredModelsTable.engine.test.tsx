/**
 * An engine row in the model list never offers to become the default. An
 * engine answers only in the Agent chat, so a default that names one would
 * leave every other surface with nothing to run on; the server refuses it too.
 * Its Edit offers only what the server changes on one.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { RegisteredModelsTable } from './RegisteredModelsTable'

let models: AgentModel[] = []

const updateModel = vi.hoisted(() => vi.fn())

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  updateModel,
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

const claudeRow = (overrides: Partial<AgentModel> = {}) =>
  model({
    id: 2,
    provider_kind: 'engine',
    model_name: 'claude_code/default',
    display_name: 'Claude Code: its default model',
    has_api_key: false,
    ...overrides,
  })

beforeEach(() => {
  models = []
  updateModel.mockReset()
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

  it('edits an engine row with only its name, its switch and its reasoning effort', async () => {
    models = [model(), claudeRow({ supports_reasoning: true })]
    updateModel.mockImplementation(async (id: number, payload: Partial<AgentModel>) => ({
      ...claudeRow({ supports_reasoning: true }),
      id,
      ...payload,
    }))
    const user = userEvent.setup()
    wrap(<RegisteredModelsTable />)

    await user.click(
      await screen.findByRole('button', { name: 'Edit Claude Code: its default model' })
    )
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('switch', { name: 'Enabled' })).toBeChecked()
    expect(within(dialog).getByRole('combobox', { name: 'Default reasoning effort' })).toBeVisible()
    for (const absent of [
      'Supports reasoning',
      'Supports vision',
      'Unreliable at tool calling',
      'API key',
      'Base URL',
    ]) {
      expect(within(dialog).queryByText(absent)).toBeNull()
    }

    const name = within(dialog).getByLabelText('Display name')
    await user.clear(name)
    await user.type(name, 'Claude for markets')
    await user.click(within(dialog).getByRole('switch', { name: 'Enabled' }))
    fireEvent.keyDown(within(dialog).getByRole('combobox', { name: 'Default reasoning effort' }), {
      key: 'ArrowDown',
    })
    fireEvent.click(await screen.findByRole('option', { name: 'High' }))
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    expect(updateModel).toHaveBeenCalledWith(2, {
      display_name: 'Claude for markets',
      enabled: false,
      default_reasoning_effort: 'high',
    })
  })

  it("sets an engine model's reasoning from its row, in the words the chat uses", async () => {
    models = [claudeRow({ supports_reasoning: true })]
    updateModel.mockResolvedValue(claudeRow({ supports_reasoning: true }))
    wrap(<RegisteredModelsTable />)

    const reasoning = await screen.findByRole('combobox', {
      name: 'Reasoning for Claude Code: its default model',
    })
    expect(reasoning).toHaveTextContent('Auto')
    fireEvent.keyDown(reasoning, { key: 'ArrowDown' })
    fireEvent.click(await screen.findByRole('option', { name: 'Medium' }))

    await waitFor(() =>
      expect(updateModel).toHaveBeenCalledWith(2, { default_reasoning_effort: 'medium' })
    )
  })
})

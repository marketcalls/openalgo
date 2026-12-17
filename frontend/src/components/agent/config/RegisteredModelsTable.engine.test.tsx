/**
 * An engine row in the model list offers to become the default once its test
 * passed, as an API row does: new chats, chat apps and routines then run on
 * it. Its Edit offers only what the server changes on one.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { RegisteredModelsTable } from './RegisteredModelsTable'

let models: AgentModel[] = []

const updateModel = vi.hoisted(() => vi.fn())
const setDefaultModel = vi.hoisted(() => vi.fn())

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  updateModel,
  setDefaultModel,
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
  setDefaultModel.mockReset()
})

describe('RegisteredModelsTable and engine rows', () => {
  it('offers the default to an engine row whose test passed, and makes it the default', async () => {
    models = [model({ is_default: true }), claudeRow()]
    setDefaultModel.mockResolvedValue(claudeRow({ is_default: true }))
    const user = userEvent.setup()
    wrap(<RegisteredModelsTable />)

    const engine = await screen.findByRole('radio', {
      name: 'Make Claude Code: its default model the default model',
    })
    expect(engine).toBeEnabled()
    await user.click(engine)

    await waitFor(() => expect(setDefaultModel).toHaveBeenCalledWith(2))
  })

  it('keeps the default control off for an engine row whose test has not passed', async () => {
    models = [
      model({ is_default: true }),
      claudeRow({ last_test_ok: false }),
      claudeRow({ id: 3, model_name: 'codex/default', display_name: 'Codex', enabled: false }),
    ]
    wrap(<RegisteredModelsTable />)

    expect(
      await screen.findByRole('radio', { name: 'Test this model before making it the default' })
    ).toBeDisabled()
    expect(
      screen.getByRole('radio', { name: 'Enable this model before making it the default' })
    ).toBeDisabled()
  })

  it("links a row whose sign-in OpenAlgo's OpenCode lacks to the Engines page, and keeps the row", async () => {
    const goSignIn =
      'Sign in to OpenCode Go on the machine running OpenAlgo, as the Engines page shows.'
    models = [
      claudeRow({
        id: 4,
        model_name: 'opencode/opencode-go/deepseek-v4.1-flash',
        display_name: 'OpenCode Go: deepseek-v4.1-flash',
        sign_in_needed: goSignIn,
      }),
      claudeRow({
        id: 5,
        model_name: 'opencode/opencode/big-pickle',
        display_name: 'OpenCode Zen: big-pickle',
        sign_in_needed: null,
      }),
    ]
    wrap(<RegisteredModelsTable />)

    const link = await screen.findByRole('link', { name: goSignIn })
    expect(link).toHaveAttribute('href', '/agent/config/engines')
    expect(link.closest('tr')).toHaveTextContent('OpenCode Go: deepseek-v4.1-flash')
    expect(screen.getAllByRole('link', { name: /^Sign in to/ })).toHaveLength(1)
    expect(screen.getByText('OpenCode Zen: big-pickle').closest('tr')).not.toHaveTextContent(
      'Sign in to'
    )
  })

  it('says under the table that an engine can be the default, and where it answers', async () => {
    models = [claudeRow()]
    wrap(<RegisteredModelsTable />)

    expect(
      await screen.findByText(/which for an engine is its safety test on the program installed now/)
    ).toBeVisible()
    expect(
      screen.getByText(/routines and the chart assistant; only voice still needs an API model/)
    ).toBeVisible()
    expect(screen.queryByText(/the chart assistant and voice still need/)).toBeNull()
    expect(screen.queryByText(/an engine cannot be the default/)).toBeNull()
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

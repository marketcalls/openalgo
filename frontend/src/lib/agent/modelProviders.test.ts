import { describe, expect, it } from 'vitest'
import { engineModelRow, modelRow } from '@/test/engineFixtures'
import { modelProviders } from './modelProviders'

describe('modelProviders', () => {
  it('lists sign-ins first, then API keys, then this computer, each engine on its own', () => {
    const providers = modelProviders(
      [
        modelRow({ id: 1, provider_kind: 'ollama', model_name: 'qwen3' }),
        engineModelRow('codex', 'Codex', { id: 2 }),
        modelRow({ id: 3, provider_kind: 'anthropic', display_name: 'Claude X' }),
        modelRow({ id: 4, provider_kind: 'litellm', model_name: 'together_ai/llama' }),
        modelRow({ id: 5, provider_kind: 'openai', model_name: 'chatgpt/gpt-6' }),
        modelRow({
          id: 6,
          provider_kind: 'openai_compatible',
          base_url: 'http://127.0.0.1:1234/v1',
        }),
        modelRow({
          id: 7,
          provider_kind: 'openai_compatible',
          base_url: 'https://api.example.com/v1',
        }),
        engineModelRow('claude_code', 'Claude Code', { id: 8 }),
        modelRow({ id: 9, provider_kind: 'openai' }),
      ],
      new Map([
        ['codex', 'Codex'],
        ['claude_code', 'Claude Code'],
      ])
    )

    expect(
      providers.map((provider) => [
        provider.section,
        provider.title,
        provider.models.map((model) => model.id),
      ])
    ).toEqual([
      ['cloud', 'Codex', [2]],
      ['cloud', 'ChatGPT plan', [5]],
      ['cloud', 'Claude Code', [8]],
      ['api', 'Anthropic', [3]],
      ['api', 'Together ai', [4]],
      ['api', 'OpenAI-compatible', [7]],
      ['api', 'OpenAI', [9]],
      ['local', 'Ollama', [1]],
      ['local', 'OpenAI-compatible', [6]],
    ])
  })
})

import { describe, expect, it } from 'vitest'
import { typedModelId, typedModelLabel, typedModelName } from './typedModel'

const typed = { name_prefix: 'opencode/typed::', providers: ['opencode', 'opencode-go'] }

describe('typedModelId', () => {
  it.each([
    ['opencode-go/brand-new-model-1', 'opencode-go/brand-new-model-1'],
    ['  openrouter/vendor/model:free  ', 'openrouter/vendor/model:free'],
    ['openai/gpt-7.1+fast', 'openai/gpt-7.1+fast'],
  ])('reads %j as a provider/model id', (query, id) => {
    expect(typedModelId(query)).toBe(id)
  })

  it.each([
    '',
    'gpt-7',
    'openai/',
    '/gpt-7',
    '-openai/gpt-7',
    'open ai/gpt-7',
    'openai/gpt 7',
    'openai/gpt\n7',
    'openai/gpt@7',
    'openai/gpt-7é',
    `${'p'.repeat(65)}/gpt-7`,
    `openai/${'m'.repeat(130)}`,
  ])('reads %j as no model', (query) => {
    expect(typedModelId(query)).toBeNull()
  })
})

describe('typedModelName', () => {
  it('names one under a provider the engine lists', () => {
    expect(typedModelName(typed, 'opencode-go/brand-new-model-1')).toBe(
      'opencode/typed::opencode-go/brand-new-model-1'
    )
    expect(typedModelLabel('opencode-go/brand-new-model-1')).toBe(
      'opencode-go/brand-new-model-1 (typed by hand)'
    )
  })

  it('names none under a provider the engine does not list', () => {
    expect(typedModelName(typed, 'someone-else/model-2')).toBeNull()
  })
})

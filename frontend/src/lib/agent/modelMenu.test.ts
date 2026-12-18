import { describe, expect, it } from 'vitest'
import type { CatalogAi } from '@/api/agent'
import { engineModelRow, modelRow } from '@/test/engineFixtures'
import { findRow, type MenuContext, menuAis, modelListing, orderedModels } from './modelMenu'

const ctx: MenuContext = { titles: new Map(), readiness: null, pin: null, hideEngines: false }

function openai(models: Array<[string, number | null]>, extra: Partial<CatalogAi> = {}): CatalogAi {
  return {
    key: 'api:openai',
    title: 'OpenAI',
    section: 'api',
    addable: true,
    default: null,
    models: models.map(([name, row]) => ({ name, label: name, reasoning: false, row_id: row })),
    ...extra,
  }
}

describe('menuAis', () => {
  it('offers the rows alone until the catalog answers', () => {
    const rows = [modelRow({ id: 1 }), engineModelRow('codex', 'Codex', { id: 2 })]

    const ais = menuAis(rows, undefined, ctx)

    expect(ais.map((ai) => [ai.key, ai.models.map((model) => model.row?.id)])).toEqual([
      ['engine:codex', [2]],
      ['api:openai', [1]],
    ])
  })

  it("joins every model a connected AI lists to the trader's rows", () => {
    const rows = [modelRow({ id: 7, model_name: 'gpt-6.1-sol', display_name: 'GPT-6.1 Sol' })]

    const [ai] = menuAis(
      rows,
      [
        openai([
          ['gpt-6.1-mini', null],
          ['gpt-6.1-sol', 7],
        ]),
      ],
      ctx
    )

    expect(ai.models.map((model) => [model.label, model.row?.id ?? null])).toEqual([
      ['gpt-6.1-mini', null],
      ['GPT-6.1 Sol', 7],
    ])
  })

  it('keeps a row the catalog does not list, and leaves a switched off row out', () => {
    const rows = [
      modelRow({ id: 3, model_name: 'ft:gpt-6.1:desk', display_name: 'Desk tune' }),
      modelRow({ id: 4, model_name: 'gpt-6.1-mini', enabled: false }),
    ]

    const [ai] = menuAis(rows, [openai([['gpt-6.1-sol', null]])], ctx)

    expect(ai.models.map((model) => model.label)).toEqual(['gpt-6.1-sol', 'Desk tune'])
  })

  it('keeps two rows of one model on different base URLs apart', () => {
    const local = (id: number, port: number) =>
      modelRow({
        id,
        provider_kind: 'openai_compatible',
        model_name: 'qwen3-32b',
        display_name: `qwen3-32b on ${port}`,
        base_url: `http://localhost:${port}/v1`,
      })

    const [ai] = menuAis([local(5, 1234), local(6, 8080)], [], ctx)

    expect(ai.key).toBe('local:openai_compatible')
    expect(ai.models.map((model) => model.row?.id)).toEqual([5, 6])
    expect(new Set(ai.models.map((model) => model.key)).size).toBe(2)
  })

  it('leaves out a listed model whose row the trader switched off, even from a stale catalog', () => {
    const rows = [
      modelRow({ id: 1, model_name: 'gpt-6.1-sol' }),
      modelRow({ id: 4, model_name: 'gpt-6.1-mini', enabled: false }),
    ]

    const [ai] = menuAis(
      rows,
      [
        openai([
          ['gpt-6.1-sol', 1],
          ['gpt-6.1-mini', 4],
          ['gpt-6.1-nano', null],
        ]),
      ],
      ctx
    )

    expect(ai.models.map((model) => [model.name, model.row?.id ?? null])).toEqual([
      ['gpt-6.1-sol', 1],
      ['gpt-6.1-nano', null],
    ])
  })

  it("keeps the trader's engine rows, its default one too, under the engine with their ids", () => {
    const rows = [
      engineModelRow('codex', 'Codex', { id: 2 }),
      engineModelRow('codex', 'Codex', {
        id: 3,
        model_name: 'codex/gpt-6',
        display_name: 'Codex: GPT-6',
      }),
    ]
    const engine: CatalogAi = {
      key: 'engine:codex',
      title: 'Codex',
      section: 'cloud',
      addable: true,
      default: 'codex/gpt-6',
      models: [
        { name: 'codex/gpt-6', label: 'GPT-6', reasoning: true, row_id: 3 },
        { name: 'codex/gpt-6-mini', label: 'GPT-6 mini', reasoning: true, row_id: null },
      ],
    }

    const [codex] = menuAis(rows, [engine], ctx)

    expect(codex.models.map((model) => [model.name, model.row?.id ?? null])).toEqual([
      ['codex/gpt-6', 3],
      ['codex/gpt-6-mini', null],
      ['codex/default', 2],
    ])
  })

  it('leaves engines out where engines do not answer', () => {
    const engine: CatalogAi = { ...openai([['codex/gpt-6', null]]), key: 'engine:codex' }

    const ais = menuAis([engineModelRow('codex', 'Codex', { id: 2 })], [engine], {
      ...ctx,
      hideEngines: true,
    })

    expect(ais).toEqual([])
  })

  it('refuses every model of another engine in a conversation pinned to one', () => {
    const engine: CatalogAi = {
      ...openai([['codex/gpt-6', null]]),
      key: 'engine:codex',
      title: 'Codex',
      section: 'cloud',
    }

    const [codex, api] = menuAis([modelRow({ id: 1 })], [engine], {
      ...ctx,
      pin: { engine: 'claude_code' },
    })

    expect(codex.refusal).toMatch(/^This conversation runs on/)
    expect(api.refusal).toMatch(/^This conversation runs on/)
  })
})

describe('modelListing', () => {
  const rows = [modelRow({ id: 9, model_name: 'm5', display_name: 'm5' })]
  const names = ['m1', 'm2', 'm3', 'm4', 'm5', 'm6', 'm7', 'm8', 'm9', 'm10']
  const [ai] = menuAis(
    rows,
    [
      openai(
        names.map((name) => [name, name === 'm5' ? 9 : null] as [string, number | null]),
        {
          default: 'm7',
        }
      ),
    ],
    ctx
  )

  it("orders the trader's own first, then the AI's default, then the rest", () => {
    expect(
      orderedModels(ai)
        .map((model) => model.name)
        .slice(0, 4)
    ).toEqual(['m5', 'm7', 'm1', 'm2'])
  })

  it('suggests four and the model in use, the rest behind Show all', () => {
    const current = ai.models.find((model) => model.name === 'm10')?.key ?? null

    const listing = modelListing(ai, '', false, current)

    expect(listing.shown.map((model) => model.name)).toEqual(['m5', 'm7', 'm1', 'm2', 'm10'])
    expect(listing.hidden).toBe(5)
    expect(listing.total).toBe(10)
  })

  it('folds nothing away when only one model would hide', () => {
    const [five] = menuAis([], [openai(names.slice(0, 5).map((name) => [name, null]))], ctx)

    const listing = modelListing(five, '', false, null)

    expect(listing.shown).toHaveLength(5)
    expect(listing.hidden).toBe(0)
  })

  it('searches labels and names, and counts what matches', () => {
    expect(modelListing(ai, 'M1', false, null).shown.map((model) => model.name)).toEqual([
      'm1',
      'm10',
    ])
    expect(modelListing(ai, 'nothing', false, null).matches).toBe(0)
  })

  it('finds the AI a row runs on', () => {
    expect(findRow([ai], 9).ai?.key).toBe('api:openai')
    expect(findRow([ai], 404)).toEqual({ ai: null, model: null })
  })
})

describe('a model typed by hand', () => {
  const opencode: CatalogAi = {
    key: 'engine:opencode',
    title: 'OpenCode',
    section: 'cloud',
    addable: true,
    default: 'opencode/default',
    models: [
      { name: 'opencode/default', label: 'Its default model', reasoning: true, row_id: null },
      {
        name: 'opencode/opencode-go/kimi-k3',
        label: 'OpenCode Go: kimi-k3',
        reasoning: true,
        row_id: null,
      },
    ],
    typed: { name_prefix: 'opencode/typed::', providers: ['opencode-go'] },
  }

  it('is offered by the search under a provider the engine lists', () => {
    const [ai] = menuAis([], [opencode], ctx)

    const listing = modelListing(ai, 'opencode-go/brand-new-1', false, null)

    expect(listing.shown.map((model) => [model.name, model.label, model.row])).toEqual([
      ['opencode/typed::opencode-go/brand-new-1', 'opencode-go/brand-new-1 (typed by hand)', null],
    ])
    expect(listing.matches).toBe(1)
  })

  it('is not offered for a model the engine lists, or under a provider it does not', () => {
    const [ai] = menuAis([], [opencode], ctx)

    expect(modelListing(ai, 'opencode-go/kimi-k3', false, null).shown.map((m) => m.name)).toEqual([
      'opencode/opencode-go/kimi-k3',
    ])
    expect(modelListing(ai, 'someone-else/model-2', false, null).shown).toEqual([])
  })

  it('is never offered by an AI that takes none', () => {
    const [ai] = menuAis([], [openai([['gpt-6.1-sol', null]])], ctx)

    expect(modelListing(ai, 'openai/gpt-7', false, null).shown).toEqual([])
  })
})

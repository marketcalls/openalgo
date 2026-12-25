import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Brain } from 'lucide-react'
import { describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { modelRow } from '@/test/engineFixtures'
import { render, screen, userEvent, within } from '@/test/test-utils'
import { PanelHero } from './bot-panel/PanelHero'
import { NavRow } from './bot-panel/rows'
import { ModelPicker } from './ModelPicker'

let models: AgentModel[] = []

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => models,
  listModelCatalog: async () => [],
}))

const css = readFileSync(join(process.cwd(), 'src', 'index.css'), 'utf8')

function ruleBody(selector: string): string {
  const start = css.indexOf(`\n${selector} {`)
  expect(start, `index.css has a top-level ${selector} rule`).toBeGreaterThan(-1)
  return css.slice(start, css.indexOf('}', start))
}

function expectClasses(element: Element | null, ...tokens: string[]) {
  expect(element).not.toBeNull()
  const classes = [...(element?.classList ?? [])]
  for (const token of tokens) expect(classes, `${token} on <${element?.tagName}>`).toContain(token)
}

const MOTION: Array<[string, string]> = [
  ['.icon-swap-in', 'icon-swap-in 140ms'],
  ['.check-pop', 'check-pop 420ms'],
  ['.check-pop path', 'check-draw 300ms 140ms'],
  ['.menu-in', 'menu-in 160ms'],
  ['.mascot-in', 'mascot-in 380ms'],
  ['.side-panel', 'panel-rise-in 240ms'],
  ['.side-panel[data-leaving]', 'panel-sink-out 240ms'],
]

describe('the agent pages move as designed', () => {
  it.each(MOTION)('%s runs %s', (selector, animation) => {
    expect(ruleBody(selector)).toContain(`animation: ${animation}`)
  })

  it('turns a chevron in 150ms and keeps the side panel 320px wide', () => {
    expect(ruleBody('.chevron-turn')).toContain('rotate 150ms')
    expect(ruleBody('.side-panel')).toContain('--side-panel-w: 320px')
  })

  it('draws every icon at a 1.9 stroke inside the agent pages', () => {
    expect(css).toMatch(
      /\[data-agent-ui\] :where\(svg\.lucide\[stroke-width='2'\]\) \{\s*stroke-width: 1\.9;/
    )
  })

  it('holds every animation still for reduced motion', () => {
    const still = css.slice(css.lastIndexOf('@media (prefers-reduced-motion: reduce)'))
    for (const selector of [
      '.icon-swap-in',
      '.check-pop',
      '.menu-in',
      '.mascot-in',
      '.side-panel',
      '.chevron-turn',
      '.data-view-skel',
    ]) {
      expect(still, selector).toContain(selector)
    }
  })
})

describe('the agent pages keep their measured sizes', () => {
  it('opens the model menu at 340px with 32px rows, and its pages keep them', async () => {
    models = [
      modelRow({ id: 1, is_default: true, supports_reasoning: true }),
      modelRow({ id: 2, model_name: 'gpt-two', display_name: 'GPT Two' }),
    ]
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker
          value={null}
          onChange={vi.fn()}
          onEffortChange={vi.fn()}
          follow={{ botName: 'Scout', modelId: null }}
          onManage={vi.fn()}
        />
      </QueryClientProvider>
    )
    const trigger = await screen.findByRole('button', { name: /^Model / })
    expectClasses(trigger, 'h-8', 'rounded-full', 'text-[13px]')
    await userEvent.click(trigger)

    expectClasses(await screen.findByRole('menu'), 'w-[340px]', 'rounded-xl', 'p-0')
    expectClasses(screen.getByRole('menuitemradio', { name: /^Use Scout's model/ }), 'h-9')
    for (const name of [/^AI: /, /^Model: /]) {
      expectClasses(screen.getByRole('menuitem', { name }), 'h-8', 'text-[13px]', 'rounded-md')
    }
    for (const level of within(screen.getByRole('group', { name: 'Thinking' })).getAllByRole(
      'menuitemradio'
    )) {
      expectClasses(level, 'h-7', 'rounded-full')
    }
    expectClasses(screen.getByRole('menuitem', { name: 'Manage models' }).parentElement, 'h-9')

    await userEvent.click(screen.getByRole('menuitem', { name: /^Model: / }))
    for (const row of within(screen.getByRole('group', { name: 'Your models' })).getAllByRole(
      'menuitemradio'
    )) {
      expectClasses(row, 'h-8', 'text-[13px]', 'rounded-md')
    }
  })

  it('keeps Show suggested only in view at the foot of a long model list', async () => {
    models = ['one', 'two', 'three', 'four', 'five', 'six'].map((name, index) =>
      modelRow({ id: index + 1, model_name: name, display_name: name, is_default: index === 0 })
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ModelPicker value={null} onChange={vi.fn()} />
      </QueryClientProvider>
    )
    await userEvent.click(await screen.findByRole('button', { name: /^Model / }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /^Model: / }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Show all 6 models' }))

    const fold = screen.getByRole('menuitem', { name: 'Show suggested only' })
    expect(fold).toHaveAttribute('aria-expanded', 'true')
    expectClasses(fold.parentElement, 'sticky', '-bottom-1.5', 'to-popover')
  })

  it('lays a panel row at least 46px tall and shows the bot at 64px', () => {
    render(
      <>
        <NavRow icon={Brain} title="Memory" onClick={vi.fn()} />
        <PanelHero
          bot={{ id: 1, name: 'Scout', description: null, color: 'green', face_color: null }}
          state="idle"
          beat={null}
          editorOpen={false}
          onToggleEditor={vi.fn()}
          onPatch={vi.fn()}
        />
      </>
    )

    expectClasses(screen.getByRole('button', { name: 'Memory' }), 'min-h-[46px]', 'px-3.5')
    const avatar = screen.getByRole('button', { name: 'Edit avatar' }).querySelector('svg')
    expect(avatar).toHaveAttribute('width', '64')
  })
})

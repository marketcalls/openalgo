import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { LearnedSkill } from '@/api/agent'
import type { SkillListing, SkillSwitch } from '@/api/agentSkills'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { SkillsPage, tokenCost } from './SkillsPage'

function skill(values: Partial<SkillSwitch>): SkillSwitch {
  return {
    name: 'openscript',
    title: 'OpenScript',
    description: 'Write an OpenScript study or strategy.',
    source: 'builtin',
    on: false,
    tokens: 236,
    readable: true,
    surfaces: ['chat', 'chart'],
    toolkits: [],
    ...values,
  }
}

const state = vi.hoisted(() => ({
  listing: null as unknown as SkillListing,
  learned: [] as LearnedSkill[],
  setOn: [] as Array<[unknown, string[]]>,
  uploads: [] as string[],
  deleted: [] as string[],
  switched: [] as Array<[string, boolean]>,
}))

vi.mock('@/api/agentSkills', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentSkills')>()),
  getSkillSwitches: async () => state.listing,
  setSkillsOn: async (owner: unknown, names: string[]) => {
    state.setOn.push([owner, names])
    state.listing = {
      ...state.listing,
      skills: state.listing.skills.map((item) => ({ ...item, on: names.includes(item.name) })),
    }
    return state.listing
  },
  uploadSkill: async (file: File) => {
    state.uploads.push(file.name)
    return { name: 'my-rules', changed: true }
  },
  deleteUploadedSkill: async (name: string) => {
    state.deleted.push(name)
  },
  switchLearnedSkill: async (_owner: unknown, name: string, enabled: boolean) => {
    state.switched.push([name, enabled])
    state.learned = state.learned.map((item) => (item.name === name ? { ...item, enabled } : item))
    return state.learned
  },
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getBotSkills: async () => state.learned,
}))

function renderPage(owner: number | 'builtin' = 7) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SkillsPage owner={owner} color={null} />
    </QueryClientProvider>
  )
}

describe("a bot's Skills page", () => {
  beforeEach(() => {
    state.listing = {
      skills: [
        skill({}),
        skill({ name: 'flow-builder', title: 'Flow', description: 'Build a flow.', tokens: 180 }),
        skill({
          name: 'my-rules',
          title: 'my-rules',
          description: 'My own rules.',
          source: 'uploaded',
          tokens: 40,
          revision: 2,
          uploaded_at: '2026-12-11T05:00:00Z',
          paths: ['SKILL.md'],
        }),
      ],
      base_tokens: 270,
      tokens_on: 0,
    }
    state.learned = []
    state.setOn = []
    state.uploads = []
    state.deleted = []
    state.switched = []
  })

  it('shows every skill off, with what each costs a message', async () => {
    renderPage()

    const openscript = await screen.findByRole('switch', { name: 'OpenScript skill' })
    expect(openscript).not.toBeChecked()
    expect(screen.getByRole('switch', { name: 'Flow skill' })).not.toBeChecked()
    expect(screen.getByText('about 236 tokens a message while on')).toBeInTheDocument()
    expect(screen.getByText(/none on, about 0 tokens a message/)).toBeInTheDocument()
    expect(screen.getByText(/also adds about 270 tokens/)).toBeInTheDocument()
  })

  it('turns one skill on for this bot alone', async () => {
    renderPage(7)

    await userEvent.click(await screen.findByRole('switch', { name: 'Flow skill' }))

    await waitFor(() => expect(state.setOn).toEqual([[7, ['flow-builder']]]))
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: 'Flow skill' })).toBeChecked()
    )
  })

  it('works the same for the built-in bot', async () => {
    renderPage('builtin')

    await userEvent.click(await screen.findByRole('switch', { name: 'OpenScript skill' }))

    await waitFor(() => expect(state.setOn).toEqual([['builtin', ['openscript']]]))
  })

  it('labels an uploaded skill and asks before deleting it', async () => {
    renderPage()

    const row = (await screen.findByRole('switch', { name: 'my-rules skill' })).closest(
      '[data-skill]'
    ) as HTMLElement
    expect(within(row).getByText('Uploaded')).toBeInTheDocument()
    expect(within(row).getByText(/version 2/)).toBeInTheDocument()

    await userEvent.click(within(row).getByRole('button', { name: 'More for my-rules' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    expect(state.deleted).toEqual([])
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog).toHaveTextContent('It goes off for every bot that has it on')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete skill' }))

    await waitFor(() => expect(state.deleted).toEqual(['my-rules']))
  })

  it('uploads a skill that arrives off for every bot', async () => {
    renderPage()
    await screen.findByRole('switch', { name: 'OpenScript skill' })

    const file = new File(['---\nname: my-rules\n---\n'], 'SKILL.md', { type: 'text/markdown' })
    await userEvent.upload(screen.getByLabelText('Skill file'), file)

    await waitFor(() => expect(state.uploads).toEqual(['SKILL.md']))
    expect(
      await screen.findByText('Uploaded my-rules. It is off for every bot until you turn it on.')
    ).toBeInTheDocument()
  })

  it('switches a learned skill off without deleting it', async () => {
    state.learned = [
      {
        name: 'trade-plan',
        description: 'Use when planning a trade',
        body: '- Size first',
        revision: 1,
        enabled: true,
      },
    ]
    renderPage()

    await userEvent.click(await screen.findByRole('switch', { name: 'trade-plan learned skill' }))

    await waitFor(() => expect(state.switched).toEqual([['trade-plan', false]]))
    expect(screen.getByText(/An off skill is kept but not read/)).toBeInTheDocument()
  })
})

describe('tokenCost', () => {
  it('reads as an estimate in Indian grouping', () => {
    expect(tokenCost(1)).toBe('about 1 token')
    expect(tokenCost(123456)).toBe('about 1,23,456 tokens')
  })
})

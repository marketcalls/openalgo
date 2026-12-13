import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BotSkillChange, LearnedSkill } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { LearnedSkills } from './LearnedSkills'

const PLAN: LearnedSkill = {
  name: 'option-trade-plan',
  description: 'Use when planning an options trade',
  body: '- Size from the stop first.\n- Name the expiry.',
  revision: 2,
  enabled: true,
}

const state = vi.hoisted(() => ({
  skills: [] as LearnedSkill[],
  changes: [] as BotSkillChange[],
  deleted: [] as Array<[unknown, string, number]>,
  undone: [] as number[],
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getBotSkills: async () => state.skills,
  getBotSkillChanges: async () => state.changes,
  deleteBotSkill: async (owner: unknown, name: string, revision: number) => {
    state.deleted.push([owner, name, revision])
    state.skills = []
    return []
  },
  undoBotSkillChange: async (_owner: unknown, changeId: number) => {
    state.undone.push(changeId)
    return state.skills
  },
}))

function change(
  id: number,
  summary: string,
  actor: BotSkillChange['actor'] = 'bot'
): BotSkillChange {
  return { id, at: '2026-12-07T09:00:00Z', actor, conversation_id: 3, name: PLAN.name, summary }
}

function renderSkills() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <LearnedSkills owner={7} />
    </QueryClientProvider>
  )
}

describe('the learned skills', () => {
  beforeEach(() => {
    state.skills = []
    state.changes = []
    state.deleted = []
    state.undone = []
  })

  it('lists each skill and shows its rules on request', async () => {
    state.skills = [PLAN]
    const user = userEvent.setup()
    renderSkills()

    expect(await screen.findByText('option-trade-plan')).toBeInTheDocument()
    expect(screen.getByText('Use when planning an options trade')).toBeInTheDocument()
    expect(screen.queryByText(/Size from the stop first/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Show option-trade-plan' }))

    expect(screen.getByText(/Size from the stop first/)).toBeInTheDocument()
  })

  it('deletes a skill at the revision shown', async () => {
    state.skills = [PLAN]
    const user = userEvent.setup()
    renderSkills()

    await user.click(await screen.findByRole('button', { name: 'Delete option-trade-plan' }))

    await waitFor(() => expect(state.deleted).toEqual([[7, 'option-trade-plan', 2]]))
    expect(await screen.findByText('No skills yet.')).toBeInTheDocument()
  })

  it('offers Undo on the latest change only', async () => {
    state.skills = [PLAN]
    state.changes = [change(9, 'Changed option-trade-plan'), change(8, 'Learned option-trade-plan')]
    const user = userEvent.setup()
    renderSkills()

    expect(await screen.findByText('Learned option-trade-plan')).toBeInTheDocument()
    const undo = screen.getAllByRole('button', { name: 'Undo' })
    expect(undo).toHaveLength(1)
    expect(screen.getAllByText(/By the bot/)).toHaveLength(2)
    await user.click(undo[0])

    await waitFor(() => expect(state.undone).toEqual([9]))
  })
})

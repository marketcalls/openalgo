import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentModel } from '@/api/agent'
import { claudeSnapshot, engineModelRow, listing, modelRow } from '@/test/engineFixtures'
import { act, renderHook, waitFor } from '@/test/test-utils'
import { useThreadEngine } from './useThreadEngine'

const rows: AgentModel[] = [
  modelRow({ id: 1, is_default: true }),
  engineModelRow('claude_code', 'Claude Code', { id: 2 }),
]

let answerModels: (models: AgentModel[]) => void = () => undefined

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: () =>
    new Promise<AgentModel[]>((resolve) => {
      answerModels = resolve
    }),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  getEngines: async () => listing([claudeSnapshot({ enabled: true, confinement: 'confined' })]),
}))

function renderThreadEngine(modelId: number | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(() => useThreadEngine(modelId), { wrapper })
}

beforeEach(() => {
  answerModels = () => undefined
})

describe('useThreadEngine', () => {
  it('pins to the engine of a turn that started before the model list answered', async () => {
    const { result } = renderThreadEngine(2)

    act(() => result.current.noteTurnStarted())
    expect(result.current.kind).toBeNull()

    await act(async () => answerModels(rows))
    expect(result.current.kind).toBe('claude_code')
    await waitFor(() => expect(result.current.title).toBe('Claude Code'))
  })

  it('leaves a conversation the page opened meanwhile as it is', async () => {
    const { result } = renderThreadEngine(2)

    act(() => result.current.noteTurnStarted())
    act(() => result.current.setKind(null))
    await act(async () => answerModels(rows))

    expect(result.current.kind).toBeNull()
  })

  it('stays unpinned when the turn ran on an API model', async () => {
    const { result } = renderThreadEngine(null)

    act(() => result.current.noteTurnStarted())
    await act(async () => answerModels(rows))

    expect(result.current.kind).toBeNull()
  })
})

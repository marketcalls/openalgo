import { QueryClient, QueryClientProvider, useQueries } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { agentQueryKeys } from '@/api/agent'
import { engineQueryKeys } from '@/api/agentEngines'
import { testSocket as socket } from '@/test/fakeSocket'
import { _resetLiveStatusForTests, useChatStep } from './liveStatus'
import { useAgentEvents } from './pageEvents'

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

const KEYS = {
  engines: engineQueryKeys.list(),
  list: agentQueryKeys.conversations({ surface: 'chat' }),
  open: agentQueryKeys.conversation(7),
  chatgpt: agentQueryKeys.chatgpt(),
  codexSignIn: engineQueryKeys.signIn('codex'),
  claudeSignIn: engineQueryKeys.signIn('claude_code'),
  bots: agentQueryKeys.bots(),
  botChanges: agentQueryKeys.botChanges(3),
  checkBacks: agentQueryKeys.checkBacks(7),
  otherCheckBacks: agentQueryKeys.checkBacks(8),
  routines: agentQueryKeys.botRoutines(3),
  builtinRoutines: agentQueryKeys.botRoutines('builtin'),
  watches: agentQueryKeys.watches(7),
  otherWatches: agentQueryKeys.watches(8),
  inbox: agentQueryKeys.inbox(),
  channels: agentQueryKeys.channels(),
  queue: agentQueryKeys.queue(7),
  otherQueue: agentQueryKeys.queue(8),
  models: agentQueryKeys.models(),
  modelCatalog: agentQueryKeys.modelCatalog(),
}

function mountAll() {
  const reads: Record<string, number> = {}
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const view = renderHook(
    () => {
      useAgentEvents()
      useQueries({
        queries: Object.entries(KEYS).map(([name, queryKey]) => ({
          queryKey,
          queryFn: () => {
            reads[name] = (reads[name] ?? 0) + 1
            return reads[name]
          },
        })),
      })
    },
    { wrapper }
  )
  return { reads, view }
}

beforeEach(() => socket.reset())

describe('useAgentEvents', () => {
  it("reads a chat's check-backs again when one in it changes, and no other chat's", async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.checkBacks).toBe(1))

    socket.push('agent_check_backs', { conversation_id: 7 })

    await waitFor(() => expect(reads.checkBacks).toBe(2))
    expect(reads.otherCheckBacks).toBe(1)
    expect(reads.list).toBe(1)
  })

  it("reads a chat's watches again when one in it changes, and no other chat's", async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.watches).toBe(1))

    socket.push('agent_watches', { conversation_id: 7 })

    await waitFor(() => expect(reads.watches).toBe(2))
    expect(reads).toMatchObject({ otherWatches: 1, checkBacks: 1, list: 1 })
  })

  it('reads the inbox again when a line reaches it, and no chat', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.inbox).toBe(1))

    socket.push('agent_inbox', {})

    await waitFor(() => expect(reads.inbox).toBe(2))
    expect(reads).toMatchObject({ watches: 1, checkBacks: 1, list: 1 })
  })

  it('reads the chat apps again when one is paired or unpaired, and nothing else', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.channels).toBe(1))

    socket.push('agent_channels', {})

    await waitFor(() => expect(reads.channels).toBe(2))
    expect(reads).toMatchObject({ inbox: 1, bots: 1, list: 1 })
  })

  it("reads a chat's waiting messages and the chat lists again, and no other chat's queue", async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.queue).toBe(1))

    socket.push('agent_queue', { conversation_id: 7 })

    await waitFor(() => expect(reads).toMatchObject({ queue: 2, list: 2 }))
    expect(reads).toMatchObject({ otherQueue: 1, open: 1, inbox: 1 })
  })

  it("reads every bot's routines again when one changes, and no chat", async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.routines).toBe(1))

    socket.push('agent_routines', {})

    await waitFor(() => expect(reads).toMatchObject({ routines: 2, builtinRoutines: 2 }))
    expect(reads).toMatchObject({ list: 1, open: 1, bots: 1 })
  })

  it('reads the engine listing and the model lists again when a check finishes, and nothing else', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.engines).toBe(1))

    socket.push('agent_engines', {})

    await waitFor(() => expect(reads).toMatchObject({ engines: 2, models: 2, modelCatalog: 2 }))
    expect(reads).toMatchObject({ list: 1, open: 1, chatgpt: 1, codexSignIn: 1 })
  })

  it('reads the chat lists again when a turn starts or ends, leaving the open chat alone', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.list).toBe(1))

    socket.push('agent_conversations', { conversation_id: 7, running: false })

    await waitFor(() => expect(reads.list).toBe(2))
    expect(reads).toMatchObject({ open: 1, engines: 1 })
  })

  it('reads the bots and their histories again when a bot changes, and no chat', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.bots).toBe(1))

    socket.push('agent_bots', {})

    await waitFor(() => expect(reads).toMatchObject({ bots: 2, botChanges: 2 }))
    expect(reads).toMatchObject({ list: 1, open: 1, engines: 1 })
  })

  it('reads only the sign-in that moved', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.codexSignIn).toBe(1))

    socket.push('agent_sign_in', { provider: 'codex' })
    await waitFor(() => expect(reads.codexSignIn).toBe(2))
    socket.push('agent_sign_in', { provider: 'chatgpt' })
    await waitFor(() => expect(reads.chatgpt).toBe(2))
    socket.push('agent_sign_in', { provider: 'something else' })

    expect(reads).toMatchObject({ claudeSignIn: 1, engines: 1 })
  })

  it('reads every agent route again each time the socket connects, the first time too', async () => {
    const { reads } = mountAll()
    await waitFor(() => expect(reads.open).toBe(1))

    socket.connect()

    await waitFor(() =>
      expect(reads).toEqual({
        engines: 2,
        list: 2,
        open: 2,
        chatgpt: 2,
        codexSignIn: 2,
        claudeSignIn: 2,
        bots: 2,
        botChanges: 2,
        checkBacks: 2,
        otherCheckBacks: 2,
        routines: 2,
        builtinRoutines: 2,
        watches: 2,
        otherWatches: 2,
        inbox: 2,
        channels: 2,
        queue: 2,
        otherQueue: 2,
        models: 2,
        modelCatalog: 2,
      })
    )
  })

  it("puts a chat's step on its sidebar row while its turn runs, and clears it once it ends", async () => {
    _resetLiveStatusForTests()
    mountAll()
    const row = renderHook(() => useChatStep(7))

    socket.push('agent_status', { conversation_id: 7, step: 'prices' })
    socket.push('agent_status', { conversation_id: 7, step: 'get_quotes' })
    await waitFor(() => expect(row.result.current).toBe('prices'))

    socket.push('agent_conversations', { conversation_id: 7, running: false })
    await waitFor(() => expect(row.result.current).toBeNull())
  })

  it('stops listening when the page goes', async () => {
    const { view } = mountAll()
    expect(socket.listeners()).toBe(12)

    view.unmount()

    expect(socket.listeners()).toBe(0)
  })
})

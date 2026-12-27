import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '@/api/agent'
import { act, renderHook, waitFor } from '@/test/test-utils'
import { NOTHING_TO_COMPACT, STOP_BEFORE_COMPACT } from './composerCommands'
import { createAgentMessage } from './useAgentStream'
import {
  isStartFreshKey,
  NOTHING_TO_START_FRESH,
  STOP_BEFORE_FRESH,
  undoableFreshStart,
  useContextControls,
} from './useContextControls'

const calls: Array<[string, number, unknown]> = []
let refusal: string | null = null
const UNDO_GONE = 'This fresh start can no longer be undone: a message came after it.'

function divider(by: string, id = 70): ChatMessage {
  return {
    id,
    conversation_id: 41,
    role: 'compaction',
    content: by === 'fresh' ? '' : 'The summary.',
    tools: [],
    notices: [{ type: 'compaction', by }] as unknown as ChatMessage['notices'],
    created_at: '2026-12-13T09:00:00Z',
  }
}

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  compactConversation: async (conversationId: number, modelId: unknown) => {
    calls.push(['compact', conversationId, modelId])
    if (refusal) throw { response: { data: { message: refusal } } }
    return divider('manual')
  },
  startFresh: async (conversationId: number) => {
    calls.push(['fresh', conversationId, null])
    if (refusal) throw { response: { data: { message: refusal } } }
    return divider('fresh')
  },
  undoFreshStart: async (conversationId: number, messageId: number) => {
    calls.push(['undo', conversationId, messageId])
    if (refusal) throw { response: { data: { message: refusal } } }
  },
}))

afterEach(() => {
  calls.length = 0
  refusal = null
})

const ANSWERED = [
  createAgentMessage('user', 'How is NIFTY?'),
  createAgentMessage('assistant', 'Up 1%.', {
    usage: {
      input_tokens: 1,
      output_tokens: 1,
      context_tokens: 150_000,
      context_window: 200_000,
    } as never,
  }),
]

function controls(overrides: Partial<Parameters<typeof useContextControls>[0]> = {}) {
  const onDivider = vi.fn()
  const onUndone = vi.fn()
  const hook = renderHook(
    (props: Partial<Parameters<typeof useContextControls>[0]>) =>
      useContextControls({
        conversationId: 41,
        messages: ANSWERED,
        running: false,
        modelId: 7,
        onDivider,
        onUndone,
        ...props,
      }),
    { initialProps: overrides }
  )
  return { ...hook, onDivider, onUndone }
}

const KEYS = { key: 'k', ctrlKey: false, metaKey: false, shiftKey: false, altKey: false }

function press(
  result: { current: ReturnType<typeof useContextControls> },
  keys: Partial<typeof KEYS>
) {
  let taken = false
  act(() => {
    taken = result.current.shortcut({ ...KEYS, ...keys })
  })
  return taken
}

describe('the context controls', () => {
  it('read the share of the window the newest answer measured', () => {
    const { result } = controls()

    expect(result.current.reading).toEqual({ tokens: 150_000, window: 200_000, percent: 75 })
  })

  it('compact the chat on the model it runs on, and put the divider in the thread', async () => {
    const { result, onDivider } = controls()

    act(() => result.current.compact())

    await waitFor(() => expect(onDivider).toHaveBeenCalledOnce())
    expect(calls).toEqual([['compact', 41, 7]])
    expect(onDivider.mock.calls[0][0]).toMatchObject({ role: 'compaction' })
    expect(onDivider.mock.calls[0][0].compaction).toEqual({ by: 'manual', summary: 'The summary.' })
  })

  it('start fresh on Ctrl+Shift+K and on Cmd+Shift+K in the box, and put its divider in the thread', async () => {
    const { result, onDivider } = controls()

    expect(press(result, { key: 'K', ctrlKey: true, shiftKey: true })).toBe(true)
    await waitFor(() => expect(onDivider).toHaveBeenCalledOnce())
    press(result, { metaKey: true, shiftKey: true })
    await waitFor(() => expect(onDivider).toHaveBeenCalledTimes(2))

    expect(calls).toEqual([
      ['fresh', 41, null],
      ['fresh', 41, null],
    ])
    expect(onDivider.mock.calls[0][0].compaction).toEqual({ by: 'fresh', summary: '' })
  })

  it.each([
    { key: 'k', ctrlKey: true },
    { key: 'k', shiftKey: true },
    { key: 'k', ctrlKey: true, shiftKey: true, altKey: true },
    { key: 'j', ctrlKey: true, shiftKey: true },
  ])('leave any other key alone: %j', (init) => {
    expect(
      isStartFreshKey({ ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, ...init })
    ).toBe(false)
  })

  it('leave Ctrl+Shift+K pressed anywhere else to the browser', () => {
    const { result } = controls()
    const event = new KeyboardEvent('keydown', {
      key: 'K',
      ctrlKey: true,
      shiftKey: true,
      cancelable: true,
    })

    act(() => {
      window.dispatchEvent(event)
    })

    expect(event.defaultPrevented).toBe(false)
    expect(calls).toEqual([])
    expect(result.current.open).toBe(false)
  })

  it('say why they cannot while the bot answers, and open the ring to say it', () => {
    const { result } = controls({ running: true })

    press(result, { ctrlKey: true, shiftKey: true })

    expect(result.current.note).toBe(STOP_BEFORE_FRESH)
    expect(result.current.open).toBe(true)
    act(() => result.current.compact())
    expect(result.current.note).toBe(STOP_BEFORE_COMPACT)
    expect(calls).toEqual([])
  })

  it('say there is nothing to start fresh from in a chat not stored yet', () => {
    const { result } = controls({ conversationId: null, messages: [] })

    act(() => result.current.startFresh())

    expect(result.current.note).toBe(NOTHING_TO_START_FRESH)
    expect(calls).toEqual([])
  })

  it("show the server's reason when it refuses", async () => {
    refusal = 'Answer the order waiting for your approval first, then start fresh.'
    const { result, onDivider } = controls()

    act(() => result.current.startFresh())

    await waitFor(() => expect(result.current.note).toBe(refusal))
    expect(result.current.open).toBe(true)
    expect(onDivider).not.toHaveBeenCalled()
    expect(result.current.startingFresh).toBe(false)
  })

  it('undo a fresh start and take its divider out, or say why not', async () => {
    const { result, onUndone } = controls()

    act(() => result.current.undoFreshStart('stored-70'))
    await waitFor(() => expect(onUndone).toHaveBeenCalledWith('stored-70'))
    expect(calls).toEqual([['undo', 41, 70]])

    refusal = UNDO_GONE
    act(() => result.current.undoFreshStart('stored-70'))
    await waitFor(() => expect(result.current.note).toBe(UNDO_GONE))
    expect(result.current.open).toBe(true)
    expect(onUndone).toHaveBeenCalledOnce()
  })

  it('offer the undo on the newest fresh start only, and not while the bot answers', () => {
    const fresh = createAgentMessage('compaction', '', {
      id: 'stored-70',
      compaction: { by: 'fresh', summary: '' },
    })
    const summary = createAgentMessage('compaction', 'The summary.', {
      id: 'stored-71',
      compaction: { by: 'manual', summary: 'The summary.' },
    })

    expect(undoableFreshStart([...ANSWERED, fresh], false)).toBe('stored-70')
    expect(undoableFreshStart([...ANSWERED, fresh], true)).toBeNull()
    expect(undoableFreshStart([fresh, ...ANSWERED], false)).toBeNull()
    expect(undoableFreshStart([...ANSWERED, summary], false)).toBeNull()
  })

  it("read the tokens against the picked model's window once it differs", () => {
    const { result, rerender } = controls()
    expect(result.current.reading).toEqual({ tokens: 150_000, window: 200_000, percent: 75 })

    rerender({ modelWindow: 1_000_000 })

    expect(result.current.reading).toEqual({ tokens: 150_000, window: 1_000_000, percent: 15 })
  })

  it('open the ring on /context and compact on /compact, or say why not', async () => {
    const { result, rerender, onDivider } = controls()

    const said: Array<string | null> = []
    act(() => {
      said.push(result.current.handleCommand('context'))
    })
    expect(result.current.open).toBe(true)
    act(() => {
      said.push(result.current.handleCommand('compact'))
    })
    expect(said).toEqual([null, null])
    await waitFor(() => expect(onDivider).toHaveBeenCalledOnce())

    rerender({ running: true })
    expect(result.current.handleCommand('compact')).toBe(STOP_BEFORE_COMPACT)
    rerender({ running: false, conversationId: null })
    expect(result.current.handleCommand('compact')).toBe(NOTHING_TO_COMPACT)
  })

  it('drop an answer that lands after the chat changed', async () => {
    const { result, rerender, onDivider } = controls()

    act(() => result.current.startFresh())
    rerender({ conversationId: 42 })

    await waitFor(() => expect(result.current.startingFresh).toBe(false))
    expect(onDivider).not.toHaveBeenCalled()
  })
})

/**
 * A long chat's summary: where its divider goes, live and reloaded, and when
 * the context reading is offered.
 */

import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '@/api/agent'
import { CONTEXT_SHOW_PERCENT, contextReading, showsContext } from './context'
import { hydrateMessages } from './hydrate'
import type { AgentFrame, UsageFrame } from './stream'
import {
  type AgentMessage,
  compactionMessage,
  createAgentMessage,
  useAgentStream,
  withCompaction,
} from './useAgentStream'

let replies: AgentFrame[] = []

vi.mock('./stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./stream')>()),
  streamAgentFrames: async ({ onFrame }: { onFrame: (frame: AgentFrame) => void }) => {
    for (const frame of replies) onFrame(frame)
  },
}))

beforeEach(() => {
  replies = []
})

const SUMMARY = 'The operator watches NIFTY and asked for one lot at 24100.'

function usage(context: Partial<UsageFrame> = {}): UsageFrame {
  return {
    type: 'usage',
    input_tokens: 900,
    output_tokens: 120,
    total_tokens: 1020,
    cached_tokens: 0,
    reasoning_tokens: 0,
    cost_usd: null,
    model: 'openai/gpt-test',
    ttft_ms: 800,
    ...context,
  }
}

async function turn(frames: AgentFrame[], before: AgentMessage[] = []) {
  replies = [
    ...frames,
    { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 7 },
    { type: 'token', delta: 'Done.' },
    { type: 'done', reason: 'stop' },
  ]
  const { result } = renderHook(() => useAgentStream())
  act(() => result.current.setConversation(7, before))
  await act(async () => {
    await result.current.send('and now?')
  })
  return result.current
}

describe('the compaction frame', () => {
  it('puts the summary before the question it was first read by', async () => {
    const earlier = [
      createAgentMessage('user', 'question 1', { id: 'stored-1' }),
      createAgentMessage('assistant', 'answer 1', { id: 'stored-2' }),
    ]

    const { messages } = await turn(
      [{ type: 'compaction', by: 'auto', message_id: 9, summary: SUMMARY }],
      earlier
    )

    expect(messages.map((message) => message.role)).toEqual([
      'user',
      'assistant',
      'compaction',
      'user',
      'assistant',
    ])
    expect(messages[2]).toMatchObject({
      id: 'stored-9',
      compaction: { by: 'auto', summary: SUMMARY },
    })
    expect(messages[4].compaction).toBeNull()
  })

  it('shows a summary already in the thread only once', () => {
    const divider = compactionMessage(9, 'auto', SUMMARY)
    const thread = [createAgentMessage('user', 'q'), divider, createAgentMessage('user', 'q2')]

    expect(withCompaction(thread, compactionMessage(9, 'auto', SUMMARY))).toBe(thread)
  })

  it('marks the answer when an engine condensed its own session', async () => {
    const { messages } = await turn([
      { type: 'compaction', by: 'engine', message_id: '', summary: '' },
    ])

    expect(messages.map((message) => message.role)).toEqual(['user', 'assistant'])
    expect(messages[1].compaction).toEqual({ by: 'engine', summary: '' })
  })

  it('keeps the context a usage frame measured', async () => {
    const { messages } = await turn([usage({ context_tokens: 150_000, context_window: 200_000 })])

    expect(messages[1].usage).toMatchObject({ context_tokens: 150_000, context_window: 200_000 })
  })

  it('leaves the context out when the frame measured none', async () => {
    const { messages } = await turn([usage()])

    expect('context_tokens' in (messages[1].usage ?? {})).toBe(false)
  })
})

function stored(overrides: Partial<ChatMessage>): ChatMessage {
  return {
    id: 1,
    conversation_id: 7,
    role: 'assistant',
    content: '',
    tools: [],
    notices: [],
    created_at: '2026-12-05T00:00:00+00:00',
    ...overrides,
  }
}

describe('a reloaded conversation', () => {
  it('shows a stored summary as its divider', () => {
    const [divider] = hydrateMessages([
      stored({
        id: 12,
        role: 'compaction',
        content: SUMMARY,
        notices: [
          { type: 'compaction', by: 'manual', first_kept_message_id: 10, folded_messages: 8 },
        ],
      }),
    ])

    expect(divider).toMatchObject({
      id: 'stored-12',
      role: 'compaction',
      compaction: { by: 'manual', summary: SUMMARY },
    })
  })

  it('marks an answer whose engine condensed its session', () => {
    const [answer] = hydrateMessages([
      stored({ content: 'Answered.', notices: [{ type: 'compaction', by: 'engine' }] }),
    ])

    expect(answer.role).toBe('assistant')
    expect(answer.compaction).toEqual({ by: 'engine', summary: '' })
  })

  it('reads the context of a stored answer, and none from an older row', () => {
    const [measured, older] = hydrateMessages([
      stored({
        id: 2,
        notices: [{ ...usage(), context_tokens: 4000, context_window: 128_000 }],
      }),
      stored({ id: 4, notices: [usage()] }),
    ])

    expect(measured.usage).toMatchObject({ context_tokens: 4000, context_window: 128_000 })
    expect('context_tokens' in (older.usage ?? {})).toBe(false)
  })
})

function answered(tokens: number | undefined, window: number | null = 200_000): AgentMessage {
  return createAgentMessage('assistant', 'a', {
    usage: {
      ...usage(),
      ...(tokens === undefined ? {} : { context_tokens: tokens, context_window: window }),
    },
  })
}

describe('the context reading', () => {
  it('reads the newest answer that measured one', () => {
    const reading = contextReading([
      answered(120_000),
      createAgentMessage('user', 'q'),
      answered(undefined),
    ])

    expect(reading).toEqual({ tokens: 120_000, window: 200_000, percent: 60 })
    expect(showsContext(reading)).toBe(true)
  })

  it('is quiet below the share worth showing', () => {
    const tokens = ((CONTEXT_SHOW_PERCENT - 1) / 100) * 200_000

    expect(showsContext(contextReading([answered(tokens)]))).toBe(false)
  })

  it('has none for a model whose window is unknown', () => {
    expect(contextReading([answered(150_000, null)])).toBeNull()
  })

  it('has none once a summary follows the answer it measured', () => {
    expect(contextReading([answered(190_000), compactionMessage(5, 'manual', SUMMARY)])).toBeNull()
  })
})

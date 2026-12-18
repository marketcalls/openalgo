import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { UsageBilling } from '@/api/agent'
import type { AgentFrame, AgentStreamRequest, EngineRequestFrame, UsageFrame } from './stream'
import { type AgentMessage, createAgentMessage, useAgentStream } from './useAgentStream'

/** A frame to deliver, or a wait the stream holds open on before the next one. */
type Step = AgentFrame | ((signal?: AbortSignal) => Promise<void>)

let replies: Step[] = []

/** What each stream was asked for, in order. */
const requests: Array<{ path: string; body: unknown }> = []

vi.mock('./stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./stream')>()),
  streamAgentFrames: async ({ path, body, signal, onFrame }: AgentStreamRequest) => {
    requests.push({ path, body })
    for (const step of replies) {
      if (typeof step === 'function') await step(signal)
      else onFrame(step)
    }
  },
}))

function untilAborted(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve) =>
    signal?.addEventListener('abort', () => resolve(), { once: true })
  )
}

function nextTask(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0))
}

function usageFrame(billing?: UsageBilling): UsageFrame {
  return {
    type: 'usage',
    input_tokens: 900,
    output_tokens: 120,
    total_tokens: 1020,
    cached_tokens: 0,
    reasoning_tokens: 0,
    cost_usd: null,
    model: 'claude-opus-5-5',
    ttft_ms: 800,
    ...(billing ? { billing } : {}),
  }
}

async function answerWith(frames: AgentFrame[]) {
  replies = [
    { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 7 },
    { type: 'token', delta: 'Hello' },
    ...frames,
    { type: 'done', reason: 'stop' },
  ]
  const { result } = renderHook(() => useAgentStream())
  await act(async () => {
    await result.current.send('hi')
  })
  return result.current.messages.find((message) => message.role === 'assistant')
}

beforeEach(() => {
  replies = []
  requests.length = 0
})

describe('useAgentStream usage', () => {
  it.each([
    'engine',
    'subscription',
    'metered',
  ] as const)('keeps the %s billing a live usage frame carries', async (billing) => {
    const answer = await answerWith([usageFrame(billing)])

    expect(answer?.usage?.billing).toBe(billing)
    expect(answer?.usage?.cost_usd).toBeNull()
  })

  it('leaves billing out when the frame carries none, as a reload does', async () => {
    const answer = await answerWith([usageFrame()])

    expect(answer?.usage).not.toBeNull()
    expect('billing' in (answer?.usage ?? {})).toBe(false)
  })
})

describe('useAgentStream steps', () => {
  it('keeps a call the trader declined as declined, started or not, and never failed', async () => {
    const answer = await answerWith([
      { type: 'tool_start', id: 'a', name: 'place_order', args: {}, writes: true },
      {
        type: 'tool_end',
        id: 'a',
        name: 'place_order',
        ok: false,
        result: 'x',
        duration: 61,
        declined: true,
        failed: false,
        reason: null,
      },
      {
        type: 'tool_end',
        id: 'b',
        name: 'request_mcp_action',
        ok: false,
        result: 'x',
        duration: 1,
        declined: true,
        failed: false,
        reason: null,
      },
    ])

    expect(answer?.tools.map((tool) => [tool.id, tool.declined, tool.failed])).toEqual([
      ['a', true, undefined],
      ['b', true, undefined],
    ])
  })

  it('keeps whether a call failed and why, as the server said, started or not', async () => {
    const answer = await answerWith([
      { type: 'tool_start', id: 'a', name: 'place_order', args: {}, writes: true },
      {
        type: 'tool_end',
        id: 'a',
        name: 'place_order',
        ok: true,
        result: 'x',
        duration: 0.1,
        failed: true,
        reason: 'Margin is short.',
      },
      {
        type: 'tool_end',
        id: 'b',
        name: 'save_flow',
        ok: false,
        result: 'x',
        duration: 0.1,
        failed: true,
        reason: null,
      },
      {
        type: 'tool_end',
        id: 'c',
        name: 'get_funds',
        ok: true,
        result: 'x',
        duration: 0.1,
        failed: false,
        reason: null,
      },
    ])

    expect(answer?.tools.map((tool) => [tool.id, tool.failed, tool.reason])).toEqual([
      ['a', true, 'Margin is short.'],
      ['b', true, undefined],
      ['c', undefined, undefined],
    ])
  })

  it('keeps whether a call changes something, as the server said', async () => {
    const answer = await answerWith([
      { type: 'tool_start', id: 'a', name: 'routine_delete', args: {}, writes: true },
      { type: 'tool_start', id: 'b', name: 'get_quote', args: {}, writes: false },
    ])

    expect(answer?.tools.map((tool) => [tool.id, tool.writes])).toEqual([
      ['a', true],
      ['b', undefined],
    ])
  })

  it('keeps the mark of a call that ran nothing on its step, started or not', async () => {
    const answer = await answerWith([
      { type: 'tool_start', id: 'a', name: 'read_ui_guide', args: { topic: 'openui' } },
      {
        type: 'tool_end',
        id: 'a',
        name: 'read_ui_guide',
        ok: false,
        result: 'Nothing ran.',
        duration: 0,
        misnamed: true,
      },
      {
        type: 'tool_end',
        id: 'b',
        name: 'get_quote',
        ok: false,
        result: 'Nothing ran.',
        duration: 0,
        misnamed: true,
      },
      { type: 'tool_end', id: 'c', name: 'get_depth', ok: false, result: 'Refused.', duration: 0 },
    ])

    expect(answer?.tools.map((tool) => [tool.id, tool.misnamed])).toEqual([
      ['a', true],
      ['b', true],
      ['c', undefined],
    ])
  })
})

const START: AgentFrame = {
  type: 'start',
  run_id: 'run-1',
  session_id: 'session-1',
  conversation_id: 7,
}

const ORDER_REQUEST: EngineRequestFrame = {
  type: 'engine_request',
  run_id: 'run-1',
  request_id: 'req-1',
  kind: 'order',
  tool: 'place_order',
  server: null,
  args: { symbol: 'SBIN', exchange: 'NSE', quantity: 1 },
  summary: 'Buy 1 SBIN on NSE at market (MIS).',
  missing: [],
  expires_at: 1_800_000_300,
}

function lastAnswer(messages: AgentMessage[]): AgentMessage | undefined {
  return messages.filter((message) => message.role === 'assistant').at(-1)
}

describe('useAgentStream engine requests', () => {
  it('keeps the turn streaming while a request waits, and folds its outcome in', async () => {
    let release = () => {}
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    replies = [
      START,
      { type: 'token', delta: 'Placing it.' },
      ORDER_REQUEST,
      () => held,
      {
        type: 'engine_request_resolved',
        run_id: 'run-1',
        request_id: 'req-1',
        decision: 'allow',
        source: 'user',
      },
      { type: 'token', delta: ' Order 42 is open.' },
      { type: 'done', reason: 'stop' },
    ]
    const { result } = renderHook(() => useAgentStream())

    let sending: Promise<void> = Promise.resolve()
    act(() => {
      sending = result.current.send('buy 1 SBIN at market')
    })
    await waitFor(() => expect(lastAnswer(result.current.messages)?.engineRequests).toHaveLength(1))

    const waiting = lastAnswer(result.current.messages)
    expect(waiting?.streaming).toBe(true)
    expect(result.current.running).toBe(true)
    expect(waiting?.engineRequests[0]).toMatchObject({
      outcome: { status: 'pending' },
      at: 'Placing it.'.length,
      vizBefore: 0,
    })
    expect(waiting?.engineRequests[0].request).toMatchObject({
      request_id: 'req-1',
      kind: 'order',
      summary: 'Buy 1 SBIN on NSE at market (MIS).',
      missing: [],
    })

    await act(async () => {
      release()
      await sending
    })

    const answered = lastAnswer(result.current.messages)
    expect(answered?.engineRequests[0].outcome).toEqual({
      status: 'resolved',
      decision: 'allow',
      source: 'user',
    })
    expect(answered?.content).toBe('Placing it. Order 42 is open.')
    expect(answered?.streaming).toBe(false)
  })

  it.each([
    ['a done frame', [{ type: 'done', reason: 'stop' }]],
    ['an error frame', [{ type: 'error', message: 'The engine stopped.', kind: 'provider' }]],
    ['a dropped connection', []],
  ] as Array<
    [string, AgentFrame[]]
  >)('marks a request still pending at %s as ended', async (_ending, tail) => {
    replies = [START, ORDER_REQUEST, ...tail]
    const { result } = renderHook(() => useAgentStream())

    await act(async () => {
      await result.current.send('buy 1 SBIN at market')
    })

    const answer = lastAnswer(result.current.messages)
    expect(answer?.streaming).toBe(false)
    expect(answer?.engineRequests.map((item) => item.outcome)).toEqual([{ status: 'ended' }])
  })

  it('leaves a decided request as it was when the stream ends', async () => {
    replies = [
      START,
      ORDER_REQUEST,
      {
        type: 'engine_request_resolved',
        run_id: 'run-1',
        request_id: 'req-1',
        decision: 'deny',
        source: 'timeout',
      },
    ]
    const { result } = renderHook(() => useAgentStream())

    await act(async () => {
      await result.current.send('buy 1 SBIN at market')
    })

    expect(lastAnswer(result.current.messages)?.engineRequests[0].outcome).toEqual({
      status: 'resolved',
      decision: 'deny',
      source: 'timeout',
    })
  })
})

describe('useAgentStream rejoin', () => {
  const question = () => createAgentMessage('user', 'How is NIFTY?', { id: 'stored-31' })
  const liveStart: AgentFrame = {
    type: 'start',
    run_id: 'run-9',
    session_id: 'session-9',
    conversation_id: 7,
    user_message_id: 31,
  }

  it('replays the running answer after the stored question', async () => {
    replies = [liveStart, { type: 'token', delta: 'Still ' }, { type: 'token', delta: 'working' }]
    const { result } = renderHook(() => useAgentStream())

    let followed = false
    await act(async () => {
      result.current.setConversation(7, [question()])
      followed = await result.current.rejoin()
    })

    expect(followed).toBe(true)
    expect(requests).toEqual([{ path: '/conversations/7/live', body: { after: 0 } }])
    expect(result.current.messages.map((item) => [item.id, item.content])).toEqual([
      ['stored-31', 'How is NIFTY?'],
      [expect.stringMatching(/^assistant-/), 'Still working'],
    ])
    expect(result.current.messages[1].runId).toBe('run-9')
    expect(result.current.running).toBe(false)
  })

  it('adds nothing when no answer is left to follow', async () => {
    replies = []
    const { result } = renderHook(() => useAgentStream())

    let followed = true
    await act(async () => {
      result.current.setConversation(7, [question()])
      followed = await result.current.rejoin()
    })

    expect(followed).toBe(false)
    expect(result.current.messages.map((item) => item.id)).toEqual(['stored-31'])
  })

  it('follows nothing in a chat that has no id yet', async () => {
    const { result } = renderHook(() => useAgentStream())

    let followed = true
    await act(async () => {
      followed = await result.current.rejoin()
    })

    expect(followed).toBe(false)
    expect(requests).toEqual([])
  })

  it('keeps following a chat opened while another was answering', async () => {
    replies = [
      { type: 'start', run_id: 'run-5', session_id: 'session-5', conversation_id: 5 },
      { type: 'token', delta: 'Old answer' },
      untilAborted,
    ]
    const { result } = renderHook(() => useAgentStream())
    let first: Promise<void> = Promise.resolve()
    act(() => {
      first = result.current.send('first question')
    })
    await waitFor(() => expect(result.current.running).toBe(true))

    replies = [liveStart, nextTask, { type: 'token', delta: 'Live answer' }]
    let followed = false
    await act(async () => {
      result.current.setConversation(7, [question()])
      followed = await result.current.rejoin()
      await first
    })

    expect(followed).toBe(true)
    expect(result.current.messages.map((item) => item.content)).toEqual([
      'How is NIFTY?',
      'Live answer',
    ])
    expect(result.current.running).toBe(false)
  })
})

describe('useAgentStream questions', () => {
  it('puts the questions asked on the answer', async () => {
    const answer = await answerWith([
      { type: 'question', id: 'q_1', questions: [{ question: 'Which expiry?', options: [] }] },
      { type: 'question', id: 'q_2', questions: [] },
    ])

    expect(answer?.questions).toEqual([
      { id: 'q_1', questions: [{ question: 'Which expiry?', options: [] }] },
    ])
  })
})

describe('useAgentStream steer', () => {
  const steered = (answerId: number | string): AgentFrame => ({
    type: 'steered',
    content: 'And BANKNIFTY?',
    message_id: 41,
    answer_id: answerId,
  })

  it('closes the answer so far, then shows the message, then streams the rest', async () => {
    replies = [
      { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 7 },
      { type: 'token', delta: 'Looking at NIFTY.' },
      steered(40),
      { type: 'token', delta: 'BANKNIFTY is up.' },
      { type: 'done', reason: 'stop' },
    ]
    const { result } = renderHook(() => useAgentStream())

    await act(async () => {
      await result.current.send('How is NIFTY?')
    })

    expect(result.current.messages.map((item) => [item.id, item.role, item.content])).toEqual([
      [expect.stringMatching(/^user-/), 'user', 'How is NIFTY?'],
      ['stored-40', 'assistant', 'Looking at NIFTY.'],
      ['stored-41', 'user', 'And BANKNIFTY?'],
      [expect.stringMatching(/^assistant-/), 'assistant', 'BANKNIFTY is up.'],
    ])
    expect(result.current.messages[1].streaming).toBe(false)
    expect(result.current.messages.map((item) => item.sentMidTurn)).toEqual([
      false,
      false,
      true,
      false,
    ])
  })

  it('shows only the message when the answer had nothing yet', async () => {
    replies = [
      { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 7 },
      steered(''),
      { type: 'token', delta: 'BANKNIFTY is up.' },
      { type: 'done', reason: 'stop' },
    ]
    const { result } = renderHook(() => useAgentStream())

    await act(async () => {
      await result.current.send('How is NIFTY?')
    })

    expect(result.current.messages.map((item) => [item.role, item.content])).toEqual([
      ['user', 'How is NIFTY?'],
      ['user', 'And BANKNIFTY?'],
      ['assistant', 'BANKNIFTY is up.'],
    ])
  })

  it('adds nothing twice for a page that rejoined after the split was stored', async () => {
    replies = [
      {
        type: 'start',
        run_id: 'run-9',
        session_id: 'session-9',
        conversation_id: 7,
        user_message_id: 31,
      },
      { type: 'token', delta: 'Looking at NIFTY.' },
      steered(40),
      { type: 'token', delta: 'BANKNIFTY is up.' },
    ]
    const { result } = renderHook(() => useAgentStream())

    await act(async () => {
      result.current.setConversation(7, [
        createAgentMessage('user', 'How is NIFTY?', { id: 'stored-31' }),
        createAgentMessage('assistant', 'Looking at NIFTY.', { id: 'stored-40' }),
        createAgentMessage('user', 'And BANKNIFTY?', { id: 'stored-41' }),
      ])
      await result.current.rejoin()
    })

    expect(result.current.messages.map((item) => [item.id, item.content])).toEqual([
      ['stored-31', 'How is NIFTY?'],
      ['stored-40', 'Looking at NIFTY.'],
      ['stored-41', 'And BANKNIFTY?'],
      [expect.stringMatching(/^assistant-/), 'BANKNIFTY is up.'],
    ])
  })
})

describe('prose on either side of a tool call', () => {
  it('reads as two paragraphs where the model wrote no space between them', async () => {
    const answer = await answerWith([
      { type: 'token', delta: ', on guesses.' },
      { type: 'tool_start', id: 't1', name: 'web_search', args: {} },
      { type: 'tool_end', id: 't1', name: 'web_search', ok: true, result: 'found' },
      { type: 'token', delta: "I've" },
      { type: 'token', delta: ' drawn it.' },
    ])

    expect(answer?.content).toBe("Hello, on guesses.\n\nI've drawn it.")
    expect(answer?.tools[0].at).toBe('Hello, on guesses.'.length)
  })
})

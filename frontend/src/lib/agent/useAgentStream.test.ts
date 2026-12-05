import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { UsageBilling } from '@/api/agent'
import type { AgentFrame, UsageFrame } from './stream'
import { useAgentStream } from './useAgentStream'

let replies: AgentFrame[] = []

vi.mock('./stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./stream')>()),
  streamAgentFrames: async ({ onFrame }: { onFrame: (frame: AgentFrame) => void }) => {
    for (const frame of replies) onFrame(frame)
  },
}))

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

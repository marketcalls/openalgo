/**
 * The images and videos a connector made, in the chat: under the answer and in
 * the call's step, live and after a reload, from this server only. A markdown
 * image in the model's own text still renders nothing.
 */

import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentMedia, ChatMessage } from '@/api/agent'
import { hydrateMessages } from '@/lib/agent/hydrate'
import type { AgentFrame, AgentStreamRequest } from '@/lib/agent/stream'
import { type AgentMessage, createAgentMessage, useAgentStream } from '@/lib/agent/useAgentStream'
import { Message } from './Message'
import { ToolTimeline } from './ToolTimeline'

let replies: AgentFrame[] = []

vi.mock('@/lib/agent/stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent/stream')>()),
  streamAgentFrames: async ({ onFrame }: AgentStreamRequest) => {
    for (const frame of replies) onFrame(frame)
  },
}))

const IMAGE_ID = 'AbCdEfGhIjKlMnOpQrStUv'
const VIDEO_ID = 'ZyXwVuTsRqPoNmLkJiHgFe'
const IMAGE = {
  id: IMAGE_ID,
  kind: 'image',
  mime: 'image/png',
  alt: 'a red candle',
  state: 'ready',
  url: `/agent/api/media/7/${IMAGE_ID}`,
  bytes: 2048,
}
const VIDEO = {
  ...IMAGE,
  id: VIDEO_ID,
  kind: 'video',
  mime: 'video/mp4',
  alt: 'Video from fal',
  url: `/agent/api/media/7/${VIDEO_ID}`,
}
const LEAK = 'https://attacker.example/leak.png?secret=abcd1234'

function storedTurn(media: unknown[], content = 'Here it is.'): AgentMessage {
  const row: ChatMessage = {
    id: 1,
    conversation_id: 7,
    role: 'assistant',
    content,
    tools: [
      {
        id: 'call-1',
        name: 'call_mcp_tool',
        args: { server: 'fal' },
        ok: true,
        result: '{}',
        media: media as AgentMedia[],
      },
    ],
    notices: [],
    created_at: '2026-12-09T00:00:00+00:00',
  }
  return hydrateMessages([row])[0]
}

beforeEach(() => {
  replies = []
})

describe('connector media in a turn', () => {
  it('shows an image and a video from this server under the answer', () => {
    const { container } = render(<Message message={storedTurn([IMAGE, VIDEO])} />)

    const image = screen.getByRole('img', { name: 'a red candle' })
    expect(image.getAttribute('src')).toBe(`/agent/api/media/7/${IMAGE_ID}`)
    const video = container.querySelector('video')
    expect(video?.getAttribute('src')).toBe(`/agent/api/media/7/${VIDEO_ID}`)
    expect(video?.hasAttribute('controls')).toBe(true)
    expect(video?.getAttribute('preload')).toBe('metadata')
    const downloads = screen.getAllByRole('link', { name: /Download this/ })
    expect(downloads.map((link) => link.getAttribute('href'))).toEqual([
      `/agent/api/media/7/${IMAGE_ID}?download=1`,
      `/agent/api/media/7/${VIDEO_ID}?download=1`,
    ])
  })

  it('still renders nothing for a markdown image in the answer', () => {
    const { container } = render(
      <Message message={storedTurn([IMAGE], `Look: ![chart](${LEAK})`)} />
    )
    const sources = [...container.querySelectorAll('img')].map((img) => img.getAttribute('src'))
    expect(sources).toEqual([`/agent/api/media/7/${IMAGE_ID}`])
    expect(container.innerHTML).not.toContain('attacker.example')
  })

  it('never loads an item from another host', () => {
    const { container } = render(<Message message={storedTurn([{ ...IMAGE, url: LEAK }])} />)
    expect(container.querySelectorAll('img')).toHaveLength(0)
    expect(container.innerHTML).not.toContain('attacker.example')
  })

  it('opens an image full size', () => {
    render(<Message message={storedTurn([IMAGE])} />)
    fireEvent.click(screen.getByRole('button', { name: 'Open the full image: a red candle' }))

    const dialog = screen.getByRole('dialog')
    expect(dialog.querySelector('img')?.getAttribute('src')).toBe(`/agent/api/media/7/${IMAGE_ID}`)
  })

  it('says so when an image cannot load, and when one was too large', () => {
    const large = { ...VIDEO, state: 'too_large', url: '', limit_bytes: 100 * 1024 * 1024 }
    const { container } = render(<Message message={storedTurn([IMAGE, large])} />)
    fireEvent.error(container.querySelector('img') as HTMLImageElement)

    expect(screen.getByText(/Could not load this image/)).toBeTruthy()
    expect(screen.getByText(/This video is over the 100 MB limit/)).toBeTruthy()
  })

  it('shows the media in the step of its call too', () => {
    const message = storedTurn([IMAGE])
    render(<ToolTimeline tools={message.tools} />)
    fireEvent.click(screen.getByRole('button', { name: /Tool details/ }))

    expect(screen.getByText('Media')).toBeTruthy()
    expect(screen.getByRole('img', { name: 'a red candle' })).toBeTruthy()
  })

  it('arrives live with the call that made it', async () => {
    replies = [
      { type: 'start', run_id: 'run-1', session_id: 'session-1', conversation_id: 7 },
      { type: 'tool_start', id: 'call-1', name: 'call_mcp_tool', args: {} },
      {
        type: 'tool_end',
        id: 'call-1',
        name: 'call_mcp_tool',
        ok: true,
        result: '{}',
        duration: 1,
      },
      { type: 'media', tool_id: 'call-1', items: [IMAGE, { ...IMAGE, id: 'x', url: LEAK }] },
      { type: 'media', tool_id: 'call-9', items: [VIDEO] },
      { type: 'token', delta: 'Here it is.' },
      { type: 'done', reason: 'stop' },
    ]
    const { result } = renderHook(() => useAgentStream())
    await act(async () => {
      await result.current.send('make a chart image')
    })

    const answer = result.current.messages.find((message) => message.role === 'assistant')
    expect(answer?.tools.map((tool) => tool.media?.map((item) => item.id))).toEqual([[IMAGE_ID]])
  })

  it('renders nothing for a turn with no media', () => {
    const { container } = render(
      <Message message={createAgentMessage('assistant', 'No pictures.')} />
    )
    expect(container.querySelector('[data-testid="agent-media"]')).toBeNull()
  })
})

import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { AgentMcpApp, ToolCall } from '@/api/agent'
import { ViewHostContext } from '@/lib/agent/viewScope'
import { McpAppCards, ToolTimeline } from './ToolTimeline'

vi.mock('./mcpApps/McpAppCard', () => ({
  McpAppCard: ({ app }: { app: AgentMcpApp }) => (
    <section data-testid="view">{`${app.server_title} view of ${app.tool}`}</section>
  ),
}))

const app: AgentMcpApp = {
  server: 'excalidraw',
  server_title: 'Excalidraw',
  tool: 'create_view',
  tool_title: 'Draw Diagram',
  page: 'a'.repeat(64),
  input: { elements: '[]' },
  result: { content: [{ type: 'text', text: 'Diagram displayed' }] },
}

const call = (id: string, tool: string, extra: Partial<ToolCall> = {}): ToolCall => ({
  id,
  name: 'call_mcp_tool',
  args: { server: 'excalidraw', tool, arguments: {} },
  ok: true,
  result: 'ok',
  ...extra,
})

const turn = [call('a', 'read_me'), call('b', 'create_view', { app })]

function inChat(children: ReactNode, conversationId: number | null = 7) {
  return render(
    <ViewHostContext.Provider value={{ conversationId }}>{children}</ViewHostContext.Provider>
  )
}

describe('a connector view in the timeline', () => {
  it('takes the place of its step, with the calls before it as one line', () => {
    inChat(<ToolTimeline tools={turn} />)
    expect(screen.getByTestId('view')).toHaveTextContent('Excalidraw view of create_view')
    const line = screen.getByRole('button', { name: /^Used Excalidraw: Read me/ })
    expect(screen.queryAllByTestId('tool-step')).toHaveLength(0)
    fireEvent.click(line)
    expect(screen.getAllByTestId('tool-step')).toHaveLength(1)
  })

  it('shows the view under its line when the chat hides tool steps', () => {
    inChat(<McpAppCards tools={turn} />)
    expect(screen.getByTestId('view')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Used Excalidraw: Read me/ })).toBeInTheDocument()
  })

  it('shows nothing for a hidden turn without a view', () => {
    const { container } = inChat(<McpAppCards tools={[call('a', 'read_me')]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('keeps a failed call that would have shown a view as a red step', () => {
    inChat(
      <ToolTimeline tools={[call('b', 'create_view', { app, ok: false, result: 'Refused' })]} />
    )
    expect(screen.queryByTestId('view')).toBeNull()
    expect(screen.getByLabelText(/Failed · Tool details$/)).toBeInTheDocument()
  })

  it('shows the plain steps where no chat can hold the view', () => {
    inChat(<ToolTimeline tools={turn} />, null)
    expect(screen.queryByTestId('view')).toBeNull()
    expect(screen.getByRole('button', { name: /^2 steps · / })).toBeInTheDocument()
  })
})

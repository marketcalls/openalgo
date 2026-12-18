import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { AgentMcpApp, ToolCall } from '@/api/agent'
import { groupToolSteps } from '@/lib/agent/toolStepLabel'
import { ViewHostContext } from '@/lib/agent/viewScope'
import { McpAppCards, ToolTimeline } from './ToolTimeline'

vi.mock('./mcpApps/McpAppCard', () => ({
  McpAppCard: ({ app }: { app: AgentMcpApp }) => (
    <section data-testid="view">{`view ${app.call.slice(0, 1)}`}</section>
  ),
}))

/** Chat 113's turns, as stored by 2.0.4.2: each `create_view` showed its own view. */
const view = (call: string): AgentMcpApp => ({
  server: 'excalidraw',
  server_title: 'Excalidraw',
  tool: 'create_view',
  tool_title: 'Draw Diagram',
  page: 'f'.repeat(64),
  call: call.repeat(64),
})

const answered = (checkpoint: string) =>
  `<tool_result result="r3-rsr" tool="call_mcp_tool" server="excalidraw" mcp_tool="create_view" trust="third-party">\n{"ok":true,"content":{"summary":"Diagram displayed! Checkpoint id: \\"${checkpoint}\\".","data":{"checkpointId":"${checkpoint}"}}}\n</tool_result>`

const elements = (first: string) =>
  `[${first}{"type":"rectangle","id":"s1","x":230,"y":480,"width":200,"height":70}]`

function draw(
  id: string,
  at: number,
  shown: AgentMcpApp | null,
  checkpoint: string,
  from: string | null
): ToolCall {
  const restore = from ? `{"type":"restoreCheckpoint","id":"${from}"},` : ''
  return {
    id,
    name: 'call_mcp_tool',
    args: { server: 'excalidraw', tool: 'create_view', arguments: { elements: elements(restore) } },
    at,
    ok: true,
    result: answered(checkpoint),
    ...(shown ? { app: shown } : {}),
  }
}

const search = (id: string, at: number): ToolCall => ({
  id,
  name: 'web_search',
  args: { query: 'NSE co-location' },
  at,
  ok: true,
  result: 'results',
})

/** Turn 2 of chat 113: two searches, then three chained `create_view` calls. */
const chained = [
  search('w1', 77),
  search('w2', 77),
  draw('d1', 77, view('1'), '214fb170341b4848a5', null),
  draw('d2', 77, view('2'), 'e691ab3717854f8184', '214fb170341b4848a5'),
  draw('d3', 77, view('3'), '9c0d1e2f3a4b5c6d7e', 'e691ab3717854f8184'),
]

function inChat(children: ReactNode) {
  return render(
    <ViewHostContext.Provider value={{ conversationId: 113 }}>{children}</ViewHostContext.Provider>
  )
}

describe('a view drawn in steps', () => {
  it('shows one view, the last drawing, with the earlier steps on its line', () => {
    inChat(<ToolTimeline tools={chained} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 3'])
    const line = screen.getByRole('button', { name: /^Used Excalidraw: / })
    fireEvent.click(line)
    expect(screen.getAllByTestId('tool-step')).toHaveLength(2)
  })

  it('shows one view in a chat that hides its tool steps', () => {
    inChat(<McpAppCards tools={chained} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 3'])
  })

  it('reads turn 1 of chat 113, with its refused call, as one view', () => {
    const refused: ToolCall = {
      ...draw('d0', 0, null, '', null),
      ok: false,
      failed: true,
      result: "The 'arguments' argument is invalid: they exceed 4000 characters.",
    }
    const turn = [refused, draw('d1', 0, view('1'), 'aa11bb22cc33dd44ee', null)]
    turn.push(draw('d2', 0, view('2'), 'ff55aa66bb77cc88dd', 'aa11bb22cc33dd44ee'))

    inChat(<ToolTimeline tools={turn} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 2'])
  })

  it('carries on across prose when the later call names the earlier drawing', () => {
    const turn = [
      draw('d1', 10, view('1'), '214fb170341b4848a5', null),
      draw('d2', 60, view('2'), 'e691ab3717854f8184', '214fb170341b4848a5'),
    ]

    expect(groupToolSteps(turn).filter((item) => item.kind === 'app')).toHaveLength(1)
  })

  it('shows both views of two separate diagrams with prose between them', () => {
    const turn = [
      draw('d1', 10, view('1'), '214fb170341b4848a5', null),
      draw('d2', 60, view('2'), 'e691ab3717854f8184', null),
    ]

    inChat(<ToolTimeline tools={turn} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual([
      'view 1',
      'view 2',
    ])
  })

  it('shows both views when another tool ran between two separate diagrams', () => {
    const turn = [
      draw('d1', 10, view('1'), '214fb170341b4848a5', null),
      search('w1', 10),
      draw('d2', 10, view('2'), 'e691ab3717854f8184', null),
    ]

    expect(groupToolSteps(turn).filter((item) => item.kind === 'app')).toHaveLength(2)
  })
})

describe('a view while the model is still drawing it', () => {
  const twoDrawn = chained.slice(0, 4)

  it('shows one line counting the steps, and no view', () => {
    inChat(<McpAppCards tools={twoDrawn} live textLength={77} />)

    expect(screen.queryByTestId('view')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Drawing in Excalidraw, step 2')
  })

  it('counts the drawing call that is still running', () => {
    const running = { ...draw('d3', 77, null, '', '9c0d'), ok: undefined, result: undefined }

    inChat(<ToolTimeline tools={[...twoDrawn, running]} live textLength={77} />)

    expect(screen.getByRole('status')).toHaveTextContent('Drawing in Excalidraw, step 3')
    expect(screen.queryAllByTestId('tool-step')).toHaveLength(0)
  })

  it('shows the last drawing once prose comes after it', () => {
    inChat(<McpAppCards tools={twoDrawn} live textLength={120} />)

    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 2'])
  })

  it('shows the last drawing once the model calls another tool', () => {
    inChat(<McpAppCards tools={[...twoDrawn, search('w3', 77)]} live textLength={77} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 2'])
  })

  it('shows the last drawing once the turn ends', () => {
    inChat(<McpAppCards tools={twoDrawn} textLength={77} />)

    expect(screen.getAllByTestId('view').map((node) => node.textContent)).toEqual(['view 2'])
  })
})

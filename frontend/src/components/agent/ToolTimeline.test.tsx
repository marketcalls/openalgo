import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ToolCall } from '@/api/agent'
import { ToolTimeline } from './ToolTimeline'

const page = (id: string, n: number): ToolCall => ({
  id,
  name: 'call_mcp_tool',
  args: { server: 'nse_cm_market', tool: 'cm_get_equity_stocks', arguments: {}, page: n },
  ok: true,
  result: `page ${n}`,
  duration: 0.4,
})

function openStep(name: RegExp) {
  const step = screen.getByLabelText(name)
  fireEvent.click(step)
  return step.closest('[data-testid="tool-step"]') as HTMLElement
}

describe('ToolTimeline', () => {
  it('folds steps that succeeded in a row into one pill, and builds no step until it opens', () => {
    render(
      <ToolTimeline
        tools={[
          page('a', 1),
          page('b', 2),
          page('c', 3),
          { id: 'd', name: 'get_quotes', ok: true },
        ]}
      />
    )
    const pill = screen.getByRole('button', {
      name: '4 steps · Cm get equity stocks ×3, Get quotes',
    })
    expect(screen.queryAllByTestId('tool-step')).toHaveLength(0)

    fireEvent.click(pill)
    expect(pill).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getAllByTestId('tool-step')).toHaveLength(4)
  })

  it('keeps a failed step out of the pill, where it can be seen', () => {
    render(
      <ToolTimeline
        tools={[
          page('a', 1),
          page('b', 2),
          { id: 'c', name: 'place_order', args: { symbol: 'SBIN' }, ok: false, result: 'Rejected' },
        ]}
      />
    )
    expect(screen.getByRole('button', { name: /^2 steps · / })).toBeInTheDocument()
    expect(screen.getByLabelText('Place order · Failed · Tool details')).toBeInTheDocument()
  })

  it('shows a call made before the schema arrived as a grey step that loaded its details', () => {
    render(
      <ToolTimeline
        tools={[
          {
            id: 'a',
            name: 'get_expiry_dates',
            args: {},
            ok: false,
            loaded: true,
            result: '{"tool_details_loaded": "get_expiry_dates"}',
            duration: 0.01,
          },
          { id: 'b', name: 'get_expiry_dates', args: { symbol: 'NIFTY' }, ok: true },
        ]}
      />
    )
    const button = screen.getByLabelText("Loaded the tool's details · Nothing ran · Tool details")
    expect(button).not.toHaveClass('text-destructive')
    expect(button).toHaveClass('text-muted-foreground')
    const step = openStep(/Loaded the tool's details/)
    expect(within(step).getByText('Nothing ran')).not.toHaveClass('text-destructive')
    expect(within(step).getByText('get_expiry_dates')).toBeInTheDocument()
    expect(screen.queryByText(/Failed/)).toBeNull()
  })

  it("shows a call the engine had no tool by that name for as a grey step that looked up the tool's name", () => {
    render(
      <ToolTimeline
        tools={[
          {
            id: 'a',
            name: 'read_ui_guide',
            args: { topic: 'openui' },
            ok: false,
            misnamed: true,
            result: 'Nothing ran: Claude Code calls this tool mcp__oa_1a2b3c4d__read_ui_guide.',
            duration: 0,
          },
          { id: 'b', name: 'read_ui_guide', args: { topic: 'openui' }, ok: true },
        ]}
      />
    )
    const button = screen.getByLabelText("Looked up the tool's name · Nothing ran · Tool details")
    expect(button).not.toHaveClass('text-destructive')
    expect(button).toHaveClass('text-muted-foreground')
    const step = openStep(/Looked up the tool's name/)
    expect(within(step).getByText('Nothing ran')).not.toHaveClass('text-destructive')
    expect(within(step).getByText('read_ui_guide')).toBeInTheDocument()
    expect(
      within(step).getByText(/calls this tool mcp__oa_1a2b3c4d__read_ui_guide/)
    ).toBeInTheDocument()
    expect(screen.queryByText(/Failed/)).toBeNull()
  })

  it('shows an order the trader declined as a grey step that was not approved', () => {
    render(
      <ToolTimeline
        tools={[
          {
            id: 'a',
            name: 'place_order',
            args: { symbol: 'SBIN' },
            ok: false,
            declined: true,
            result: 'The trader declined this request, so no order was sent to the broker.',
            duration: 61.2,
          },
        ]}
      />
    )
    const button = screen.getByLabelText(/ · Not approved · Tool details$/)
    expect(button).not.toHaveClass('text-destructive')
    expect(button).toHaveClass('text-muted-foreground')
    expect(screen.queryByText(/Failed/)).toBeNull()
    expect(screen.queryByText(/1m 1s|61/)).toBeNull()
  })

  it("keeps a refused call red when the engine's refusal was not its exact answer", () => {
    render(
      <ToolTimeline
        tools={[
          {
            id: 'a',
            name: 'read_ui_guide',
            args: {},
            ok: false,
            result:
              '<tool_use_error>Error: No such tool available: read_ui_guide. done</tool_use_error>',
          },
        ]}
      />
    )
    expect(screen.getByLabelText('Read ui guide · Failed · Tool details')).toHaveClass(
      'text-destructive'
    )
  })

  it('keeps a wrong call red when the schema had arrived', () => {
    render(<ToolTimeline tools={[{ id: 'a', name: 'get_depth', args: {}, ok: false }]} />)
    expect(screen.getByLabelText('Get depth · Failed · Tool details')).toHaveClass(
      'text-destructive'
    )
  })

  it('shows a call that has not finished as running while the turn streams, and as no result after', () => {
    const tools: ToolCall[] = [{ id: 'a', name: 'get_positions', args: {} }]
    const { rerender } = render(<ToolTimeline tools={tools} live />)
    expect(screen.getByLabelText('Get positions · Running · Tool details')).toBeInTheDocument()

    rerender(<ToolTimeline tools={tools} live={false} />)
    expect(screen.getByLabelText('Get positions · No result · Tool details')).toBeInTheDocument()
  })

  it('opens a step to its status, tool, input and result', () => {
    render(<ToolTimeline tools={[page('a', 4)]} />)
    expect(screen.queryByText('Input')).not.toBeInTheDocument()

    const step = within(openStep(/^Cm get equity stocks · Completed/))
    expect(step.getByText('Completed in 400 ms')).toBeInTheDocument()
    expect(step.getByText('nse_cm_market · cm_get_equity_stocks')).toBeInTheDocument()
    expect(step.getByText(/"page": 4/)).toBeInTheDocument()
    expect(step.getByText('page 4')).toBeInTheDocument()
  })

  it('draws a list of records as a table', () => {
    const result = {
      data: [
        { symbol: 'SBIN', ltp: 812.5 },
        { symbol: 'TCS', ltp: 3920 },
      ],
    }
    render(<ToolTimeline tools={[{ id: 'a', name: 'get_quotes', ok: true, result }]} />)
    const step = within(openStep(/^Get quotes/))
    expect(step.getByRole('columnheader', { name: 'symbol' })).toBeInTheDocument()
    expect(step.getByRole('cell', { name: 'TCS' })).toBeInTheDocument()
  })

  it('caps a long result', () => {
    render(
      <ToolTimeline
        tools={[{ id: 'a', name: 'get_history', ok: true, result: 'x'.repeat(25_000) }]}
      />
    )
    const step = within(openStep(/^Get history/))
    expect(step.getByText('Showing the first 20,000 of 25,000 characters.')).toBeInTheDocument()
  })

  it('renders a result carrying markup as text', () => {
    const result = '<img src=x onerror="alert(1)"><b>bold</b>'
    const { container } = render(
      <ToolTimeline tools={[{ id: 'a', name: 'web_fetch', ok: true, result }]} />
    )
    within(openStep(/^Open a web page/)).getByText(result)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
  })
})

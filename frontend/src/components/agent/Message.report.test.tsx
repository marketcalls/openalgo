import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'

describe("a routine's report", () => {
  it('says which routine reported and when, and links to its run', () => {
    const report = createAgentMessage('assistant', 'NIFTY gapped up 1.2%.', {
      report: {
        routineId: 4,
        routine: 'Gap scan',
        runId: 9,
        runChat: 31,
        at: '2026-12-07T03:51:10+00:00',
        question: null,
      },
    })

    render(
      <MemoryRouter>
        <Message message={report} />
      </MemoryRouter>
    )

    const caption = screen.getByTestId('report-caption')
    expect(caption).toHaveTextContent('Gap scan')
    expect(caption).toHaveTextContent('Mon 7 Dec, 09:21 IST')
    expect(
      screen.getByRole('link', { name: 'See run of Gap scan, Mon 7 Dec, 09:21 IST' })
    ).toHaveAttribute('href', '/agent/c/31')
    expect(screen.getByText('NIFTY gapped up 1.2%.')).toBeInTheDocument()
  })

  it('shows no caption on a reply of the bot', () => {
    render(<Message message={createAgentMessage('assistant', 'Hello.')} />)

    expect(screen.queryByTestId('report-caption')).toBeNull()
  })
})

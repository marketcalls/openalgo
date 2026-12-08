import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { compactionMessage, createAgentMessage } from '@/lib/agent/useAgentStream'
import { render, screen } from '@/test/test-utils'
import {
  COMPACTION_HINT,
  COMPACTION_TITLE,
  ENGINE_COMPACTION_HINT,
  ENGINE_COMPACTION_TITLE,
} from './CompactionNote'
import { COMPACT_NOW, COMPACTING, ContextReadingPill } from './ContextReading'
import { Message } from './Message'

const SUMMARY = 'The operator asked for one lot of NIFTY25DECFUT at 24100; order 42 filled.'

describe('the summary divider', () => {
  it('opens to the summary the agent continues from', async () => {
    const user = userEvent.setup()
    render(<Message message={compactionMessage(9, 'auto', SUMMARY)} />)

    expect(screen.queryByText(SUMMARY)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: COMPACTION_TITLE }))

    expect(screen.getByText(COMPACTION_HINT)).toBeInTheDocument()
    expect(screen.getByText(SUMMARY)).toBeInTheDocument()
  })

  it("says what an engine's Compact now did, having no summary to show", async () => {
    const user = userEvent.setup()
    const { container } = render(<Message message={compactionMessage(9, 'engine', '')} />)

    await user.click(screen.getByRole('button', { name: ENGINE_COMPACTION_TITLE }))

    expect(screen.getByText(ENGINE_COMPACTION_HINT)).toBeInTheDocument()
    expect(container.querySelectorAll('p')).toHaveLength(1)
  })

  it('says so when an engine condensed its own session', () => {
    render(
      <Message
        message={createAgentMessage('assistant', 'Answered.', {
          compaction: { by: 'engine', summary: '' },
        })}
      />
    )

    expect(screen.getByText(ENGINE_COMPACTION_TITLE)).toBeInTheDocument()
    expect(screen.getByText(ENGINE_COMPACTION_HINT)).toBeInTheDocument()
  })

  it('stays out of an ordinary answer', () => {
    render(<Message message={createAgentMessage('assistant', 'Answered.')} />)

    expect(screen.queryByText(ENGINE_COMPACTION_TITLE)).not.toBeInTheDocument()
  })
})

describe('the context reading', () => {
  const reading = { tokens: 164_000, window: 200_000, percent: 82 }

  it('names the share of the window and compacts on a click', async () => {
    const user = userEvent.setup()
    const onCompact = vi.fn()
    render(
      <ContextReadingPill reading={reading} busy={false} pending={false} onCompact={onCompact} />
    )

    expect(screen.getByText('Context 164K (82% of 200K)')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: COMPACT_NOW }))

    expect(onCompact).toHaveBeenCalledOnce()
  })

  it('waits while a turn runs, and while it compacts', () => {
    const { rerender } = render(
      <ContextReadingPill reading={reading} busy pending={false} onCompact={() => {}} />
    )
    expect(screen.getByRole('button', { name: COMPACT_NOW })).toBeDisabled()

    rerender(<ContextReadingPill reading={reading} busy={false} pending onCompact={() => {}} />)
    expect(screen.getByRole('button', { name: COMPACTING })).toBeDisabled()
  })

  it('offers no button where OpenAlgo cannot compact the chat', () => {
    render(<ContextReadingPill reading={reading} busy={false} pending={false} />)

    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('the quick model note', () => {
  it('names the quick model under an answer it gave', () => {
    render(
      <Message
        message={createAgentMessage('assistant', 'Answered.', { quickModel: 'Claude Haiku 5.5' })}
      />
    )

    expect(screen.getByTestId('quick-model-note')).toHaveTextContent(
      'Answered by the quick model, Claude Haiku 5.5'
    )
  })

  it('stays out of an answer from the chosen model', () => {
    render(<Message message={createAgentMessage('assistant', 'Answered.')} />)

    expect(screen.queryByTestId('quick-model-note')).not.toBeInTheDocument()
  })
})

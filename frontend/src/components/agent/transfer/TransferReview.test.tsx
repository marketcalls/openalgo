import { describe, expect, it, vi } from 'vitest'
import type { TransferChoices } from '@/api/agentTransfer'
import { render, screen, userEvent, within } from '@/test/test-utils'
import { botReview, transferReview } from '@/test/transferFixtures'
import { TransferReviewView } from './TransferReview'

const LINE =
  '- 2026-12-01 · imported from "OpenAlgo export of 2026-12-10" · The trader wants orders sized at 10 lots'

function renderReview(onChoices: (choices: TransferChoices) => void) {
  const review = transferReview({
    imported_before: true,
    bots: [
      botReview({
        target: 7,
        target_name: 'Options desk',
        targets: [
          { value: 'new', label: 'A new bot' },
          { value: 7, label: 'Options desk' },
          { value: 9, label: 'Night desk' },
        ],
        earlier: 9,
        note_offers: [LINE],
      }),
    ],
    connectors: {
      added: [],
      offered: [{ key: 'zzz', title: 'Alpha data', host: 'mcp.example.com', taken: false }],
    },
  })
  render(
    <TransferReviewView review={review} choices={{ bots: { 'bot-1': 7 } }} onChoices={onChoices} />
  )
}

describe('TransferReviewView', () => {
  it('shows each merged note word for word, unticked, and ticks it by its text', async () => {
    const user = userEvent.setup()
    const onChoices = vi.fn()
    renderReview(onChoices)

    const note = screen.getByRole('checkbox', { name: LINE })
    expect(note).not.toBeChecked()
    expect(screen.getByText(/go to Options desk's memory archive/)).toBeInTheDocument()

    await user.click(note)

    expect(onChoices).toHaveBeenLastCalledWith({
      bots: { 'bot-1': 7 },
      notes: { 'bot-1': [LINE] },
    })
  })

  it("offers the trader's own connector unticked, naming its host", async () => {
    const user = userEvent.setup()
    const onChoices = vi.fn()
    renderReview(onChoices)

    const connectors = screen.getByRole('region', { name: 'Connectors' })
    const offer = within(connectors).getByRole('checkbox', {
      name: /Use your connector Alpha data \(mcp\.example\.com\)/,
    })
    expect(offer).not.toBeChecked()

    await user.click(offer)

    expect(onChoices).toHaveBeenLastCalledWith({
      bots: { 'bot-1': 7 },
      connectors: { zzz: true },
    })
  })

  it('names the bot an earlier import of the file went into', () => {
    renderReview(vi.fn())

    expect(screen.getByText('Last time it went into Night desk.')).toBeInTheDocument()
    expect(screen.getByText(/Each bot still comes in as a new bot/)).toBeInTheDocument()
  })
})

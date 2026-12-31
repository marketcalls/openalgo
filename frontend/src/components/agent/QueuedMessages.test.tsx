import { describe, expect, it, vi } from 'vitest'
import type { QueuedMessage } from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { FILES_HELD, QueuedMessages } from './QueuedMessages'

function item(id: number, content: string, extra: Partial<QueuedMessage> = {}): QueuedMessage {
  return { id, conversation_id: 7, content, created_at: '2026-12-06T10:00:00', ...extra }
}

const TWO = [item(1, 'And BANKNIFTY?'), item(2, 'Then the option chain')]

function renderStrip({
  running = true,
  items = TWO,
  error = null,
  canSteer = true,
  waitsOnCard = false,
}: {
  running?: boolean
  items?: QueuedMessage[]
  error?: string | null
  canSteer?: boolean
  waitsOnCard?: boolean
} = {}) {
  const handlers = { onRemove: vi.fn(), onEdit: vi.fn(), onSteer: vi.fn(), onRestart: vi.fn() }
  render(
    <QueuedMessages
      items={items}
      running={running}
      canSteer={canSteer}
      waitsOnCard={waitsOnCard}
      botName="Options desk"
      error={error}
      {...handlers}
    />
  )
  return handlers
}

describe('QueuedMessages', () => {
  it('shows nothing when nothing waits', () => {
    renderStrip({ items: [] })
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('steers all of them into the running answer, or the next one', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip()

    expect(screen.getByRole('region', { name: '2 queued messages' })).toBeInTheDocument()
    expect(screen.getByText('Sends when this turn finishes.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Steer all' }))
    await user.click(screen.getByRole('button', { name: 'More ways to send the queued messages' }))
    await user.click(screen.getByRole('menuitem', { name: 'Steer next' }))

    expect(handlers.onSteer.mock.calls).toEqual([[true], [false]])
  })

  it('stops and sends the next one or all of them', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip()

    await user.click(screen.getByRole('button', { name: 'More ways to send the queued messages' }))
    await user.click(screen.getByRole('menuitem', { name: 'Stop and send next' }))
    await user.click(screen.getByRole('button', { name: 'More ways to send the queued messages' }))
    await user.click(screen.getByRole('menuitem', { name: 'Stop and send all' }))

    expect(handlers.onRestart.mock.calls).toEqual([[false], [true]])
  })

  it('says Steer for one message', () => {
    renderStrip({ items: [TWO[0]] })
    expect(screen.getByRole('button', { name: 'Steer' })).toBeInTheDocument()
  })

  it('offers no steering while the answer waits on the trader, and says why', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip({ canSteer: false, waitsOnCard: true })

    expect(screen.queryByRole('button', { name: 'Steer all' })).toBeNull()
    expect(
      screen.getByText('Sends after you answer the card above. A message never answers it for you.')
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Stop and send all' }))

    expect(handlers.onRestart).toHaveBeenCalledWith(true)
  })

  it('offers no Send now while the answer that ended waits on a card', () => {
    renderStrip({ running: false, canSteer: false, waitsOnCard: true })

    expect(screen.queryByRole('button', { name: 'Send now' })).toBeNull()
    expect(
      screen.getByText('Sends after you answer the card above. A message never answers it for you.')
    ).toBeInTheDocument()
  })

  it('sends them now when no answer runs', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip({ running: false })

    await user.click(screen.getByRole('button', { name: 'Send now' }))

    expect(handlers.onSteer).toHaveBeenCalledWith(true)
  })

  it('shows a message on its way in as steering, with nothing to press on it', () => {
    renderStrip({ items: [item(1, 'Going in', { steering: true }), item(2, 'Waiting')] })

    expect(screen.getByText('Steering')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /^Delete queued message/ })).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Steer' })).toBeInTheDocument()
  })

  it('says when files wait for the next turn', () => {
    renderStrip({ items: [item(1, 'This chart', { held: 'files' })] })
    expect(screen.getByText(FILES_HELD)).toBeInTheDocument()
  })

  it('edits and deletes the message it is beside', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip()

    await user.click(screen.getByRole('button', { name: 'Edit queued message 2 of 2' }))
    await user.click(screen.getByRole('button', { name: 'Delete queued message 1 of 2' }))

    expect(handlers.onEdit).toHaveBeenCalledWith(TWO[1])
    expect(handlers.onRemove).toHaveBeenCalledWith(TWO[0])
  })

  it('shows a refusal even with nothing waiting', () => {
    renderStrip({
      items: [],
      error: 'At most 10 messages can wait in a chat. Send or remove one first.',
    })
    expect(screen.getByRole('alert')).toHaveTextContent('At most 10 messages')
  })
})

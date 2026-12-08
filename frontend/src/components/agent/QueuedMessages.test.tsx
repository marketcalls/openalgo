import { describe, expect, it, vi } from 'vitest'
import type { QueuedMessage } from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { QueuedMessages } from './QueuedMessages'

function item(id: number, content: string): QueuedMessage {
  return { id, conversation_id: 7, content, created_at: '2026-12-06T10:00:00' }
}

const TWO = [item(1, 'And BANKNIFTY?'), item(2, 'Then the option chain')]

function renderStrip(running: boolean, items = TWO, error: string | null = null, steers = false) {
  const handlers = { onRemove: vi.fn(), onEdit: vi.fn(), onSendNow: vi.fn() }
  render(
    <QueuedMessages items={items} running={running} steers={steers} error={error} {...handlers} />
  )
  return handlers
}

describe('QueuedMessages', () => {
  it('shows nothing when nothing waits', () => {
    renderStrip(false, [])
    expect(screen.queryByRole('region', { name: 'Messages waiting to send' })).toBeNull()
  })

  it('lists what waits, and lets only the first go ahead of its turn', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip(true)

    expect(screen.getByText('2 waiting, sent in turn as each answer ends')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Stop and send' })).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Stop and send' }))

    expect(handlers.onSendNow).toHaveBeenCalledWith(TWO[0])
  })

  it('says Send now when no answer runs', () => {
    renderStrip(false)
    expect(screen.getByRole('button', { name: 'Send now' })).toBeInTheDocument()
  })

  it('says Send now on an engine, whose answer takes it without stopping', () => {
    renderStrip(true, TWO, null, true)
    expect(screen.getByRole('button', { name: 'Send now' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop and send' })).toBeNull()
  })

  it('edits and removes the message it is beside', async () => {
    const user = userEvent.setup()
    const handlers = renderStrip(true)

    await user.click(screen.getAllByRole('button', { name: 'Edit this message' })[1])
    await user.click(screen.getAllByRole('button', { name: 'Remove this message' })[0])

    expect(handlers.onEdit).toHaveBeenCalledWith(TWO[1])
    expect(handlers.onRemove).toHaveBeenCalledWith(TWO[0])
  })

  it('shows a refusal even with nothing waiting', () => {
    renderStrip(true, [], 'At most 10 messages can wait in a chat. Send or remove one first.')
    expect(screen.getByRole('alert')).toHaveTextContent('At most 10 messages')
  })
})

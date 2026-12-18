import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Watch } from '@/api/agent'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import { Message } from './Message'
import { Watches } from './Watches'

function watch(id: number, values: Partial<Watch> = {}): Watch {
  return {
    id,
    conversation_id: 7,
    bot_id: null,
    symbol: 'NIFTY',
    exchange: 'NSE_INDEX',
    condition: 'above',
    level: 124450,
    orderid: null,
    note: 'Check the straddle',
    status: 'watching',
    set_price: 124380,
    last_price: 124401.5,
    expires_at: '2026-12-14T04:30:00+00:00',
    created_at: '2026-12-07T04:30:00+00:00',
    send_to: [],
    ...values,
  }
}

describe('Watches', () => {
  it('says a paused watch is not checked, and where to resume it', () => {
    render(
      <Watches
        items={[watch(1, { status: 'paused' })]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
      />
    )

    expect(screen.getByRole('region', { name: 'Watches' })).toHaveTextContent(
      'Paused, not checked until resumed on the Automations page: NIFTY at or above 1,24,450.00: Check the straddle'
    )
  })

  it('says where its answer also goes and offers no channel that is not set up', async () => {
    const onSendTo = vi.fn()
    const item = watch(3, { send_to: ['telegram', 'whatsapp'] })
    render(
      <Watches
        items={[item]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
        channels={['telegram', 'whatsapp']}
        onSendTo={onSendTo}
      />
    )

    expect(screen.getByText('Also sent to Telegram and WhatsApp.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Also send to: Check the straddle' }))
    const telegram = await screen.findByRole('menuitemcheckbox', { name: 'Telegram' })
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Slack' })).not.toBeInTheDocument()
    await userEvent.click(telegram)

    expect(onSendTo).toHaveBeenCalledWith(item, 'telegram', false)
  })

  it('offers no menu for a watch that ended', () => {
    render(
      <Watches
        items={[watch(4, { status: 'expired', send_to: ['telegram'] })]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
        channels={['telegram']}
        onSendTo={vi.fn()}
      />
    )

    expect(screen.queryByRole('button', { name: /^Also send to/ })).not.toBeInTheDocument()
    expect(screen.queryByText(/Also sent to/)).not.toBeInTheDocument()
  })

  it('says what the bot watches for and stops one', async () => {
    const onCancel = vi.fn()
    render(<Watches items={[watch(1)]} error={null} botName="Desk" onCancel={onCancel} />)

    expect(screen.getByRole('region', { name: 'Watches' })).toHaveTextContent(
      'Desk watches for NIFTY at or above 1,24,450.00, last 1,24,401.50: Check the straddle'
    )
    await userEvent.click(screen.getByRole('button', { name: 'Stop watching: Check the straddle' }))

    expect(onCancel).toHaveBeenCalledWith(watch(1))
  })

  it('says when one ended unmet, with a way to clear it', async () => {
    const onCancel = vi.fn()
    const ended = watch(2, { status: 'expired', condition: 'below', level: 980 })
    render(<Watches items={[ended]} error={null} botName="Desk" onCancel={onCancel} />)

    expect(
      screen.getByText('NIFTY never got to 980.00 by Mon 14 Dec, 10:00 IST:', { exact: false })
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss: Check the straddle' }))

    expect(onCancel).toHaveBeenCalledWith(ended)
  })

  it('names an order it watches, and one still open when the watch ended', () => {
    const order = { orderid: '250408000989443', condition: 'order' as const, level: 0 }
    render(
      <Watches
        items={[
          watch(3, { ...order, symbol: 'NIFTY24DECFUT', note: 'Place the stop' }),
          watch(4, { ...order, status: 'expired', note: 'Trail it' }),
        ]}
        error={null}
        botName="Desk"
        onCancel={vi.fn()}
      />
    )

    const strip = screen.getByRole('region', { name: 'Watches' })
    expect(strip).toHaveTextContent(
      'Desk watches order 250408000989443 (NIFTY24DECFUT): Place the stop'
    )
    expect(strip).toHaveTextContent(
      'Order 250408000989443 was still open at Mon 14 Dec, 10:00 IST: Trail it'
    )
  })

  it('shows nothing when there is nothing to show', () => {
    const { container } = render(
      <Watches items={[]} error={null} botName="Desk" onCancel={vi.fn()} />
    )

    expect(container).toBeEmptyDOMElement()
  })
})

describe("a met watch's opening in the thread", () => {
  it("is a quiet line, not words in the trader's name", () => {
    const opening = createAgentMessage(
      'user',
      '[Watch] NIFTY (NSE_INDEX) is at 24,452.30, at or above 24,450.00 as you watched for: Check',
      { origin: 'watch' }
    )
    render(<Message message={opening} onEdit={vi.fn()} />)

    expect(
      screen.getByText(
        'NIFTY (NSE_INDEX) is at 24,452.30, at or above 24,450.00 as you watched for: Check'
      )
    ).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })
})

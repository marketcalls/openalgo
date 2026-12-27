import { describe, expect, it, vi } from 'vitest'
import type { DockTab } from '@/components/trading/dock/dockState'
import type { PanelId } from '@/components/trading/RightRail'
import { render, screen, userEvent, within } from '@/test/test-utils'
import { PhoneTabBar } from './PhoneTabBar'

function bar(panel: PanelId | null = null, dock: DockTab | null = null) {
  const onPanelChange = vi.fn()
  const onDockChange = vi.fn()
  render(
    <PhoneTabBar
      panel={panel}
      dock={dock}
      onPanelChange={onPanelChange}
      onDockChange={onDockChange}
    />
  )
  return { onPanelChange, onDockChange }
}

describe('PhoneTabBar', () => {
  it('marks the view that is showing', () => {
    bar('watchlist', 'positions')
    expect(screen.getByRole('button', { name: 'Positions' })).toHaveAttribute(
      'aria-current',
      'true'
    )
    expect(screen.getByRole('button', { name: 'Watchlist' })).not.toHaveAttribute('aria-current')
  })

  it('opens the watchlist and puts the book over it away', async () => {
    const { onPanelChange, onDockChange } = bar(null, 'orders')
    await userEvent.click(screen.getByRole('button', { name: 'Watchlist' }))
    expect(onPanelChange).toHaveBeenCalledWith('watchlist')
    expect(onDockChange).toHaveBeenCalledWith(null)
  })

  it('opens a book without closing the panel under it', async () => {
    const { onPanelChange, onDockChange } = bar('watchlist')
    await userEvent.click(screen.getByRole('button', { name: 'Orders' }))
    expect(onDockChange).toHaveBeenCalledWith('orders')
    expect(onPanelChange).not.toHaveBeenCalled()
  })

  it('returns to the chart by closing both', async () => {
    const { onPanelChange, onDockChange } = bar('alerts', 'trades')
    await userEvent.click(screen.getByRole('button', { name: 'Chart' }))
    expect(onPanelChange).toHaveBeenCalledWith(null)
    expect(onDockChange).toHaveBeenCalledWith(null)
  })

  it('reaches every other panel and book from More', async () => {
    bar()
    await userEvent.click(screen.getByRole('button', { name: 'More' }))
    const sheet = screen.getByRole('dialog', { name: 'More' })
    const panels = within(within(sheet).getByRole('list', { name: 'Panels' })).getAllByRole(
      'button'
    )
    expect(panels.map((b) => b.textContent)).toEqual([
      'Option chain',
      'Objects',
      'Alerts',
      'Data window',
      'Scripts',
      'Backtest',
      'Strategies',
      'Agent',
    ])
    const books = within(within(sheet).getByRole('list', { name: 'Books' })).getAllByRole('button')
    expect(books.map((b) => b.textContent)).toEqual(['Trades', 'GTT'])
  })

  it('opens a panel from More, closing the book over it and the sheet', async () => {
    const { onPanelChange, onDockChange } = bar(null, 'orders')
    await userEvent.click(screen.getByRole('button', { name: 'More' }))
    await userEvent.click(screen.getByRole('button', { name: 'Option chain' }))
    expect(onDockChange).toHaveBeenCalledWith(null)
    expect(onPanelChange).toHaveBeenCalledWith('options')
    expect(screen.queryByRole('dialog', { name: 'More' })).not.toBeInTheDocument()
  })

  it('hands focus back to More when the sheet is put away', async () => {
    bar()
    const more = screen.getByRole('button', { name: 'More' })
    await userEvent.click(more)
    expect(more).toHaveAttribute('aria-expanded', 'true')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'More' })).not.toBeInTheDocument()
    expect(more).toHaveFocus()
  })

  it('opens a book from More', async () => {
    const { onDockChange } = bar()
    await userEvent.click(screen.getByRole('button', { name: 'More' }))
    await userEvent.click(screen.getByRole('button', { name: 'GTT' }))
    expect(onDockChange).toHaveBeenCalledWith('gtt')
  })
})

import { describe, expect, it } from 'vitest'
import type { DockTab } from '@/components/trading/dock/dockState'
import type { PanelId } from '@/components/trading/RightRail'
import { render, screen } from '@/test/test-utils'
import { PhoneTabBar } from './PhoneTabBar'

function bar(panel: PanelId | null, dock: DockTab | null) {
  return <PhoneTabBar panel={panel} dock={dock} onPanelChange={() => {}} onDockChange={() => {}} />
}

describe('PhoneTabBar focus', () => {
  it('takes focus back to the chart tab when a panel closes with focus inside it', () => {
    const { rerender } = render(bar('alerts', null))
    expect(document.activeElement).toBe(document.body)
    rerender(bar(null, null))
    expect(screen.getByRole('button', { name: 'Chart' })).toHaveFocus()
  })

  it('takes focus to the tab of the panel a closed book leaves showing', () => {
    const { rerender } = render(bar('watchlist', 'positions'))
    rerender(bar('watchlist', null))
    expect(screen.getByRole('button', { name: 'Watchlist' })).toHaveFocus()
  })

  it('takes focus to More when a closed book leaves a panel only More opens', () => {
    const { rerender } = render(bar('alerts', 'orders'))
    rerender(bar('alerts', null))
    expect(screen.getByRole('button', { name: 'More' })).toHaveFocus()
  })

  it('leaves focus alone when it was not lost', () => {
    const { rerender } = render(bar('alerts', null))
    const orders = screen.getByRole('button', { name: 'Orders' })
    orders.focus()
    rerender(bar(null, null))
    expect(orders).toHaveFocus()
  })

  it('does nothing when a view opens', () => {
    const { rerender } = render(bar(null, null))
    rerender(bar('watchlist', null))
    expect(document.activeElement).toBe(document.body)
  })
})

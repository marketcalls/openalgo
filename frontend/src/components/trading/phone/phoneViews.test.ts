import { describe, expect, it } from 'vitest'
import { phoneView, viewState } from './phoneViews'

describe('phoneView', () => {
  it('shows the chart when no panel and no book is open', () => {
    expect(phoneView(null, null)).toBe('chart')
  })

  it('lights the book over a panel, because the book is drawn over it', () => {
    expect(phoneView('watchlist', 'orders')).toBe('orders')
    expect(phoneView('alerts', 'positions')).toBe('positions')
  })

  it('lights More for a book or a panel the bar has no tab for', () => {
    expect(phoneView(null, 'trades')).toBe('more')
    expect(phoneView(null, 'gtt')).toBe('more')
    expect(phoneView('options', null)).toBe('more')
    expect(phoneView('agent', null)).toBe('more')
  })

  it('lights the watchlist when it is the open panel and no book is open', () => {
    expect(phoneView('watchlist', null)).toBe('watchlist')
  })
})

describe('viewState', () => {
  it('closes the panel and the book for the chart', () => {
    expect(viewState('chart')).toEqual({ panel: null, dock: null })
  })

  it('opens the watchlist and closes the book over it', () => {
    expect(viewState('watchlist')).toEqual({ panel: 'watchlist', dock: null })
  })

  it('opens a book and leaves the panel under it alone', () => {
    expect(viewState('orders')).toEqual({ dock: 'orders' })
    expect(viewState('positions')).toEqual({ dock: 'positions' })
  })

  it('round-trips: each tab, once written, is the tab that shows', () => {
    for (const view of ['chart', 'watchlist', 'orders', 'positions'] as const) {
      const next = viewState(view)
      expect(phoneView(next.panel === undefined ? 'alerts' : next.panel, next.dock)).toBe(view)
    }
  })
})

import { describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent } from '@/test/test-utils'
import { isPanelId, type PanelId, RightRail } from './RightRail'

function rail(active: PanelId | null = null) {
  const onSelect = vi.fn()
  render(<RightRail active={active} onSelect={onSelect} />)
  return onSelect
}

describe('RightRail', () => {
  it('opens the assistant panel', async () => {
    const onSelect = rail()
    await userEvent.click(screen.getByRole('button', { name: 'Assistant' }))
    expect(onSelect).toHaveBeenCalledWith('agent')
  })

  it('closes the assistant panel from the button that opened it', async () => {
    const onSelect = rail('agent')
    const button = screen.getByRole('button', { name: 'Assistant' })
    expect(button).toHaveAttribute('aria-expanded', 'true')
    // The rail is the only way back to a full-width chart, so the button that
    // opened a panel has to put it away.
    expect(button).toHaveAttribute('aria-controls', 'oa-panel-agent')

    await userEvent.click(button)
    expect(onSelect).toHaveBeenCalledWith(null)
  })

  it('leaves the panels that were already there alone', () => {
    rail()
    expect(screen.getByRole('button', { name: 'Watchlist' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Option chain' })).toBeInTheDocument()
  })

  it('opens Objects from a glyph, not a word down the rail', async () => {
    const onSelect = rail()
    const button = screen.getByRole('button', { name: 'Objects' })
    // The rail is glyphs in identical 32px boxes. Spelling this one out made
    // its button twice the height of the three beside it, so the name reaches
    // a reader through the button and the hover tip instead of the rail.
    expect(button.textContent).toBe('')
    expect(button.querySelector('svg')).not.toBeNull()

    await userEvent.click(button)
    expect(onSelect).toHaveBeenCalledWith('objects')
  })

  it('opens Alerts from the rail, beside the objects it lists', async () => {
    const onSelect = rail()
    const button = screen.getByRole('button', { name: 'Alerts' })
    expect(button.textContent).toBe('')
    await userEvent.click(button)
    expect(onSelect).toHaveBeenCalledWith('alerts')
  })

  it('opens the data window from a glyph on the rail', async () => {
    const onSelect = rail()
    const button = screen.getByRole('button', { name: 'Data window' })
    expect(button.textContent).toBe('')
    await userEvent.click(button)
    expect(onSelect).toHaveBeenCalledWith('data')
  })

  it('still opens every panel a trader had open before the data window existed', () => {
    for (const saved of [
      'watchlist',
      'options',
      'objects',
      'alerts',
      'scripts',
      'backtest',
      'strategies',
      'agent',
    ]) {
      expect(isPanelId(saved)).toBe(true)
    }
    expect(isPanelId('data')).toBe(true)
  })

  it('recognises only the panels the rail actually renders', () => {
    // Storage outlives a release. A remembered name that no longer resolves
    // has to read as "no panel", not as one.
    expect(isPanelId('agent')).toBe(true)
    expect(isPanelId('watchlist')).toBe(true)
    expect(isPanelId('objects')).toBe(true)
    expect(isPanelId('alerts')).toBe(true)
    expect(isPanelId('depth')).toBe(false)
    expect(isPanelId(null)).toBe(false)
  })
})

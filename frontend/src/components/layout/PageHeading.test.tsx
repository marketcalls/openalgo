import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { PageHeading } from './PageHeading'

function renderAt(pathname: string) {
  const { container } = render(
    <MemoryRouter initialEntries={[pathname]}>
      <PageHeading />
    </MemoryRouter>
  )
  return container.firstElementChild as HTMLElement
}

function slashes(row: HTMLElement) {
  return Array.from(row.querySelectorAll('[aria-hidden="true"]')).map((el) => el.textContent)
}

describe('PageHeading', () => {
  it('draws a page with no parent as its title alone', () => {
    const row = renderAt('/dashboard')

    expect(row).toHaveTextContent(/^Trading Dashboard$/)
    expect(row.children).toHaveLength(1)
  })

  it('draws one parent, a slash and the title, the parent kept whole', () => {
    const row = renderAt('/logs/live')

    expect(row).toHaveTextContent(/^Logs\/Live Trading Logs$/)
    expect(row.children).toHaveLength(3)
    expect(screen.getByText('Logs')).toHaveClass(
      'hidden',
      'shrink-0',
      'whitespace-nowrap',
      'text-sm',
      'text-text-3',
      'md:inline'
    )
    expect(screen.getByText('Live Trading Logs')).not.toHaveClass('shrink-0')
    expect(slashes(row)).toEqual(['/'])
  })

  it('draws every parent in order, each followed by a slash', () => {
    const row = renderAt('/telegram/config')

    expect(row).toHaveTextContent(/^Alerts\/Telegram Bot\/Bot Configuration$/)
    expect(slashes(row)).toEqual(['/', '/'])
    for (const parent of ['Alerts', 'Telegram Bot']) {
      expect(screen.getByText(parent)).toHaveClass('truncate')
      expect(screen.getByText(parent).parentElement).toHaveClass(
        'text-sm',
        'text-text-3',
        'md:grid'
      )
    }
    // The parents give way before the title on a narrow bar.
    expect(screen.getByText('Bot Configuration')).toHaveClass('shrink-0', 'max-w-full', 'truncate')
  })

  it('drops the outermost parent whole, with its slash, when the bar is too narrow', () => {
    // jsdom does no layout, so this pins the arrangement the browser check
    // measured: the title laid out first, then the parents from the nearest
    // outwards, wrapping onto a second line the fixed height clips.
    const row = renderAt('/chartink/new')

    expect(row).toHaveClass('h-7', 'flex-row-reverse', 'flex-wrap', 'justify-end', 'overflow-clip')
    expect(screen.getByText('Create Chartink Strategy')).toHaveClass('order-first')
    const outer = screen.getByText('Platforms').parentElement as HTMLElement
    const inner = screen.getByText('Chartink Strategies').parentElement as HTMLElement
    expect(Number(inner.style.order)).toBeLessThan(Number(outer.style.order))
    expect(outer).toHaveClass('basis-0', 'grow', 'max-w-max')
    // A parent and its slash wrap together.
    expect(outer).toHaveTextContent(/^Platforms\/$/)
  })

  it('names each parent of a trail in full on hover, as it may be cut short', () => {
    renderAt('/chartink/new')

    expect(screen.getByTitle('Platforms')).toHaveTextContent('Platforms')
    expect(screen.getByTitle('Chartink Strategies')).toHaveTextContent('Chartink Strategies')
  })

  it('shows the shorter phone title below 768 and the full title from 768 up', () => {
    const row = renderAt('/tradingview')

    expect(screen.getByText('TradingView')).toHaveClass('md:hidden', 'truncate')
    expect(screen.getByText('TradingView Configuration')).toHaveClass('hidden', 'md:block')
    expect(screen.getByText('Platforms')).toHaveClass('hidden', 'md:inline')
    expect(row.children).toHaveLength(4)
  })
})

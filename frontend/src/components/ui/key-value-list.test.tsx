import { describe, expect, it } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { KeyValueList } from './key-value-list'

const QUOTE = [
  { label: 'LTP', value: '1,543.25' },
  { label: 'Bid', value: '1,543.20', tone: 'buy' as const },
  { label: 'Ask', value: '1,543.30', tone: 'sell' as const },
  { label: 'Prev Close', value: '1,526.40' },
  { label: 'Volume', value: '48.21L' },
]

describe('KeyValueList', () => {
  it('renders a description list with one term and one definition per item', () => {
    const { container } = render(<KeyValueList items={QUOTE} />)

    expect(container.querySelector('dl')).toBeInTheDocument()
    expect(screen.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'LTP',
      'Bid',
      'Ask',
      'Prev Close',
      'Volume',
    ])
    expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
      '1,543.25',
      '1,543.20',
      '1,543.30',
      '1,526.40',
      '48.21L',
    ])
  })

  it('keeps each value directly after its own label', () => {
    render(<KeyValueList items={QUOTE} />)

    for (const term of screen.getAllByRole('term')) {
      expect(term.nextElementSibling?.tagName).toBe('DD')
    }
    expect(screen.getByText('Bid').nextElementSibling).toHaveTextContent('1,543.20')
  })

  it('keeps the reading order in two columns: first half, then second half', () => {
    const { container } = render(<KeyValueList items={QUOTE} columns={2} />)

    expect(screen.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'LTP',
      'Bid',
      'Ask',
      'Prev Close',
      'Volume',
    ])
    // The grid fills down before across with three rows, so LTP, Bid and Ask
    // make the left column and Prev Close and Volume the right one.
    const list = container.querySelector('dl')
    expect(list).toHaveClass('grid-flow-col', 'grid-cols-2')
    expect(list?.style.gridTemplateRows).toBe('repeat(3, auto)')
  })

  it('shows the missing-value dash for an empty, null or absent value', () => {
    render(
      <KeyValueList
        items={[
          { label: 'Open', value: '' },
          { label: 'High', value: null },
          { label: 'Low' },
          { label: 'Close', value: '--' },
          { label: 'Change', value: 0 },
        ]}
      />
    )

    expect(screen.getAllByRole('definition').map((value) => value.textContent)).toEqual([
      '--',
      '--',
      '--',
      '--',
      '0',
    ])
  })

  it('renders rich values and passes its own attributes to the list', () => {
    const { container } = render(
      <KeyValueList
        aria-label="Market data"
        items={[{ label: 'Symbol', value: <a href="/search">RELIANCE</a>, mono: false }]}
      />
    )

    expect(container.querySelector('dl')).toHaveAttribute('aria-label', 'Market data')
    expect(screen.getByRole('link', { name: 'RELIANCE' })).toBeInTheDocument()
  })
})

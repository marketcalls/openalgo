import { describe, expect, it } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { FilterBar } from './filter-bar'

describe('FilterBar', () => {
  it('holds the page filters first and its actions after them', () => {
    render(
      <FilterBar actions={<button type="button">Refresh</button>}>
        <input aria-label="Search logs" />
      </FilterBar>
    )

    const search = screen.getByRole('textbox', { name: 'Search logs' })
    const refresh = screen.getByRole('button', { name: 'Refresh' })
    expect(search.compareDocumentPosition(refresh) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('takes a landmark role and name from the page', () => {
    render(
      <FilterBar role="search" aria-label="Filter orders">
        <input aria-label="Symbol" />
      </FilterBar>
    )

    const region = screen.getByRole('search', { name: 'Filter orders' })
    expect(region).toContainElement(screen.getByRole('textbox', { name: 'Symbol' }))
  })

  it('opens the active filters row only when filters are applied', () => {
    const { container, rerender } = render(
      <FilterBar actions={<button type="button">Filters</button>} />
    )
    expect(container.querySelector('[data-slot="filter-bar-active"]')).toBeNull()

    rerender(
      <FilterBar
        actions={<button type="button">Filters</button>}
        activeFilters={
          <>
            <span>Active Filters:</span>
            <button type="button">Clear All</button>
          </>
        }
      />
    )

    const active = container.querySelector('[data-slot="filter-bar-active"]')
    expect(active).toContainElement(screen.getByRole('button', { name: 'Clear All' }))
    expect(active).toHaveTextContent('Active Filters:')
  })

  it('draws no filters region when the bar holds only actions', () => {
    const { container } = render(<FilterBar actions={<button type="button">Export</button>} />)

    expect(container.querySelector('[data-slot="filter-bar-filters"]')).toBeNull()
    expect(screen.getByRole('button', { name: 'Export' })).toBeInTheDocument()
  })
})

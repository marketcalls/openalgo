import { describe, expect, it } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { PageHeader } from './page-header'

describe('PageHeader', () => {
  it('names the page with a level one heading by default', () => {
    render(<PageHeader title="Tools" />)

    expect(screen.getByRole('heading', { level: 1, name: 'Tools' })).toBeInTheDocument()
  })

  it('uses a level two heading when the page already has its own title', () => {
    render(<PageHeader title="Logs" level={2} />)

    expect(screen.getByRole('heading', { level: 2, name: 'Logs' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
  })

  it('shows the description and the page actions beside the title', () => {
    const { container } = render(
      <PageHeader
        title="Tools"
        description="Analytical tools for options trading and market analysis"
        actions={<button type="button">Refresh</button>}
      />
    )

    expect(
      screen.getByText('Analytical tools for options trading and market analysis')
    ).toBeInTheDocument()
    const refresh = screen.getByRole('button', { name: 'Refresh' })
    const heading = screen.getByRole('heading', { name: 'Tools' })
    // The actions come after the title block, so keyboard order reads title, then actions.
    expect(heading.compareDocumentPosition(refresh) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(container.querySelector('[data-slot="page-header-actions"]')).toContainElement(refresh)
  })

  it('draws no description or actions region when the page has none', () => {
    const { container } = render(<PageHeader title="Tools" />)

    expect(container.querySelector('[data-slot="page-header-description"]')).toBeNull()
    expect(container.querySelector('[data-slot="page-header-actions"]')).toBeNull()
  })

  it('passes its own attributes and the size through to the root', () => {
    const { container } = render(
      <PageHeader title="Positions" size="compact" id="positions-header" />
    )

    const root = container.firstChild as HTMLElement
    expect(root).toHaveAttribute('data-slot', 'page-header')
    expect(root).toHaveAttribute('data-size', 'compact')
    expect(root).toHaveAttribute('id', 'positions-header')
  })
})

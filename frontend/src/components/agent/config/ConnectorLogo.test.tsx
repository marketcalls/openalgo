import { describe, expect, it } from 'vitest'
import { builtinConnector, customConnector, moduleConnector } from '@/test/mcpFixtures'
import { fireEvent, render, screen } from '@/test/test-utils'
import { ConnectorLogo } from './ConnectorLogo'

describe('ConnectorLogo', () => {
  it("shows a module's own logo from OpenAlgo's route, square, named for the connector", () => {
    render(<ConnectorLogo connector={moduleConnector()} />)

    const logo = screen.getByRole('img', { name: 'Example Data end-of-day' })
    expect(logo).toHaveAttribute('src', '/agent/api/mcp/connectors/exampledata/logo')
    expect(logo).toHaveAttribute('width', '24')
    expect(logo).toHaveAttribute('height', '24')
    expect(logo).toHaveAttribute('referrerpolicy', 'no-referrer')
    expect(logo).not.toHaveAttribute('srcset')
  })

  it('draws nothing for a module without a logo', () => {
    const { container } = render(<ConnectorLogo connector={moduleConnector({ has_logo: false })} />)
    expect(container.innerHTML).toBe('')
  })

  it("shows the icon a custom server sent from OpenAlgo's own icon route", () => {
    const connector = customConnector({
      server_info: {
        name: 'acme',
        title: 'Acme',
        version: '',
        description: '',
        website_url: null,
        website_host: null,
        has_icon: true,
      },
    })
    render(<ConnectorLogo connector={connector} size="lg" />)

    const icon = screen.getByRole('img', { name: 'Acme research' })
    expect(icon).toHaveAttribute('src', '/agent/api/mcp/servers/acme/icon')
    expect(icon).toHaveAttribute('referrerpolicy', 'no-referrer')
  })

  it('draws nothing for a built-in or custom connector without an icon, whatever the row says', () => {
    for (const connector of [
      builtinConnector({ has_logo: true, module_slug: 'nse' }),
      customConnector({ has_logo: true, module_slug: 'acme' }),
    ]) {
      const { container, unmount } = render(<ConnectorLogo connector={connector} />)
      expect(container.querySelector('img')).toBeNull()
      unmount()
    }
  })

  it('never builds a path from a slug that is not one', () => {
    for (const slug of ['../../etc/passwd', 'https://example.com/x', 'Example', null]) {
      const { container, unmount } = render(
        <ConnectorLogo connector={moduleConnector({ module_slug: slug })} />
      )
      expect(container.querySelector('img')).toBeNull()
      unmount()
    }
  })

  it('goes away when the logo cannot be loaded, leaving the plain-text name', () => {
    const { container } = render(<ConnectorLogo connector={moduleConnector()} />)

    fireEvent.error(screen.getByRole('img'))
    expect(container.querySelector('img')).toBeNull()
  })
})

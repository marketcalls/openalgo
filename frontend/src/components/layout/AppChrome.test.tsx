import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { UPDATE_STATUS_KEY } from '@/api/updateCheck'
import { externalLinks, navItems, profileMenuItems } from '@/config/navigation'
import { useAuthStore } from '@/stores/authStore'
import { useBrokerStore } from '@/stores/brokerStore'
import { useSessionStore } from '@/stores/sessionStore'
import { useThemeStore } from '@/stores/themeStore'
import { AppChrome } from './AppChrome'

// The badge asks the server for releases; nothing here is about it.
vi.mock('./UpdateBadge', () => ({ UpdateBadge: () => null }))

type Capabilities = { broker_type: 'IN_stock' | 'crypto'; leverage_config: boolean }

function setBroker({ broker_type, leverage_config }: Capabilities) {
  useBrokerStore.setState({
    capabilities: { broker_name: 'fixture', broker_type, supported_exchanges: [], leverage_config },
    isLoaded: true,
  })
}

function renderChrome(pathname: string, props: Partial<ComponentProps<typeof AppChrome>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(UPDATE_STATUS_KEY, {
    enabled: true,
    current_version: '2.0.4.2',
    update: null,
  })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[pathname]}>
        <AppChrome {...props}>
          <p>page body</p>
        </AppChrome>
      </MemoryRouter>
    </QueryClientProvider>
  )
}

function rail() {
  return screen.getByRole('navigation', { name: 'Main' })
}

beforeEach(() => {
  useThemeStore.setState({ nav: 'rail', railExpanded: null })
  useAuthStore.setState({
    isAuthenticated: true,
    user: { username: 'trader', broker: 'zerodha', isLoggedIn: true, loginTime: null },
  })
  useSessionStore.setState({ activeSessionCount: 3 })
  setBroker({ broker_type: 'IN_stock', leverage_config: true })
})

afterEach(() => {
  useThemeStore.setState({ nav: 'rail', railExpanded: null })
  useAuthStore.setState({ user: null, isAuthenticated: false })
  useSessionStore.setState({ activeSessionCount: 0 })
  useBrokerStore.setState({ capabilities: null, isLoaded: false })
})

describe('AppChrome navigation style', () => {
  it('draws the side rail and no row of tabs in the rail style', () => {
    renderChrome('/dashboard')

    expect(rail()).toBeInTheDocument()
    expect(screen.getByRole('banner')).toHaveAttribute('data-testid', 'navbar-row')
    expect(screen.queryByRole('button', { name: 'More' })).not.toBeInTheDocument()
    expect(screen.getByText('page body')).toBeInTheDocument()
  })

  it('draws the classic navbar row and no rail in the top bar style', () => {
    useThemeStore.setState({ nav: 'top' })
    const { container } = renderChrome('/dashboard')

    expect(screen.queryByRole('button', { name: 'Expand navigation' })).not.toBeInTheDocument()
    const row = container.querySelector('[data-testid="navbar-row"]') as HTMLElement
    expect(row).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'More' })).toBeInTheDocument()
    expect(within(row).getByRole('link', { name: 'Dashboard' })).toHaveAttribute(
      'aria-current',
      'page'
    )
    expect(screen.getByText('page body')).toBeInTheDocument()
  })
})

describe('AppChrome side rail', () => {
  it('lists every navbar and profile menu entry, and Docs, exactly once', () => {
    renderChrome('/dashboard')

    for (const item of [...navItems, ...profileMenuItems, externalLinks.docs]) {
      const links = within(rail()).getAllByRole('link', { name: item.label })
      expect(links, item.label).toHaveLength(1)
      expect(links[0]).toHaveAttribute('href', item.href)
    }
    // The entries plus the logo, which leads to the dashboard as it always has.
    expect(within(rail()).getAllByRole('link')).toHaveLength(
      navItems.length + profileMenuItems.length + 2
    )
  })

  it('hides Holdings for a crypto broker, as the profile menu does', () => {
    setBroker({ broker_type: 'crypto', leverage_config: true })
    renderChrome('/dashboard')

    expect(within(rail()).queryByRole('link', { name: 'Holdings' })).not.toBeInTheDocument()
    expect(within(rail()).getByRole('link', { name: 'Leverage' })).toBeInTheDocument()
  })

  it('lists Leverage only for a broker with leverage_config', () => {
    setBroker({ broker_type: 'IN_stock', leverage_config: false })
    renderChrome('/dashboard')

    expect(within(rail()).queryByRole('link', { name: 'Leverage' })).not.toBeInTheDocument()
    expect(within(rail()).getByRole('link', { name: 'Holdings' })).toBeInTheDocument()
  })

  it('marks only the current page as current', () => {
    renderChrome('/positions')

    const current = within(rail())
      .getAllByRole('link')
      .filter((link) => link.getAttribute('aria-current') === 'page')
    expect(current).toEqual([within(rail()).getByRole('link', { name: 'Positions' })])
  })

  it('draws a sub-page under its parent without calling the parent the current page', () => {
    renderChrome('/logs/live')

    const logs = within(rail()).getByRole('link', { name: 'Logs' })
    expect(logs).not.toHaveAttribute('aria-current')
    expect(logs).toHaveClass('bg-pressed')
    expect(screen.getByRole('banner')).toHaveTextContent('Logs/Live Trading Logs')
  })

  it('starts folded below 1280 and opens on the toggle', async () => {
    const user = userEvent.setup()
    renderChrome('/dashboard')

    expect(rail()).toHaveAttribute('data-state', 'collapsed')
    await user.click(screen.getByRole('button', { name: 'Expand navigation' }))
    expect(rail()).toHaveAttribute('data-state', 'expanded')
    expect(screen.getByRole('button', { name: 'Collapse navigation' })).toBeInTheDocument()
  })

  it('keeps the fold the trader chose when the frame is drawn again', async () => {
    const user = userEvent.setup()
    const first = renderChrome('/dashboard')
    await user.click(screen.getByRole('button', { name: 'Expand navigation' }))
    await user.click(screen.getByRole('button', { name: 'Collapse navigation' }))
    await user.click(screen.getByRole('button', { name: 'Expand navigation' }))
    first.unmount()

    // A reload, or a page that draws its own frame, draws a new one.
    renderChrome('/positions')
    expect(rail()).toHaveAttribute('data-state', 'expanded')
  })

  it('opens the rail on a page that starts it folded once the trader has opened it', async () => {
    const user = userEvent.setup()
    const first = renderChrome('/dashboard')
    await user.click(screen.getByRole('button', { name: 'Expand navigation' }))
    first.unmount()

    renderChrome('/agent', { fill: true, railCollapsed: true })
    expect(rail()).toHaveAttribute('data-state', 'expanded')
  })
})

describe('AppChrome on phones', () => {
  it('opens the grouped menu sheet from the bottom bar Menu button', async () => {
    const user = userEvent.setup()
    renderChrome('/orderbook')

    await user.click(screen.getByRole('button', { name: 'Menu' }))

    const sheet = await screen.findByRole('dialog', { name: 'Navigation Menu' })
    // Decision 57: Tradebook left the bottom bar and is reached from here.
    expect(within(sheet).getByRole('link', { name: 'Tradebook' })).toHaveAttribute(
      'href',
      '/tradebook'
    )
    expect(within(sheet).getByRole('link', { name: 'Orderbook' })).toHaveAttribute(
      'aria-current',
      'page'
    )
    expect(within(sheet).getByRole('button', { name: 'Switch to Analyze mode' })).toBeEnabled()
  })

  it('starts on Close, so a key pressed as the sheet opens cannot switch the mode', async () => {
    const user = userEvent.setup()
    renderChrome('/orderbook')

    await user.click(screen.getByRole('button', { name: 'Menu' }))

    const sheet = await screen.findByRole('dialog', { name: 'Navigation Menu' })
    await waitFor(() => expect(within(sheet).getByRole('button', { name: 'Close' })).toHaveFocus())
    expect(within(sheet).getByRole('button', { name: 'Switch to Analyze mode' })).not.toHaveFocus()
  })
})

describe('AppChrome status strip', () => {
  it('shows the broker, sessions, version and copyright it already holds', () => {
    renderChrome('/dashboard')

    const strip = screen.getByRole('contentinfo')
    expect(within(strip).getByText('zerodha')).toBeInTheDocument()
    expect(within(strip).getByText('3 sessions')).toBeInTheDocument()
    expect(within(strip).getByText('v2.0.4.2')).toBeInTheDocument()
    expect(within(strip).getByText('Copyright 2026')).toBeInTheDocument()
  })
})

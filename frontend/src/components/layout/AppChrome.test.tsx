import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  act,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { UPDATE_STATUS_KEY } from '@/api/updateCheck'
import { externalLinks, navGroups, navItems, profileMenuItems } from '@/config/navigation'
import { useAuthStore } from '@/stores/authStore'
import { useBrokerStore } from '@/stores/brokerStore'
import { useSessionStore } from '@/stores/sessionStore'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'
import { AppChrome } from './AppChrome'

// The badge asks the server for releases; nothing here is about it.
vi.mock('./UpdateBadge', () => ({ UpdateBadge: () => null }))

vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

const realToggleAppMode = useThemeStore.getState().toggleAppMode

/** The server's /auth/app-info reply; any other request is a route it does not serve. */
function stubServer(version = '2.0.4.2') {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input) === '/auth/app-info') {
      return new Response(JSON.stringify({ status: 'success', version }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }
    return new Response(JSON.stringify({ status: 'error' }), { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function appInfoRequests(fetchMock: ReturnType<typeof stubServer>) {
  return fetchMock.mock.calls.filter(([input]) => String(input) === '/auth/app-info')
}

type Capabilities = { broker_type: 'IN_stock' | 'crypto'; leverage_config: boolean }

function setBroker({ broker_type, leverage_config }: Capabilities) {
  useBrokerStore.setState({
    capabilities: { broker_name: 'fixture', broker_type, supported_exchanges: [], leverage_config },
    isLoaded: true,
  })
}

function renderChrome(
  pathname: string,
  props: Partial<ComponentProps<typeof AppChrome>> = {},
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
) {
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
  stubServer()
  useThemeStore.setState({ nav: 'rail', railExpanded: null })
  useAuthStore.setState({
    isAuthenticated: true,
    user: { username: 'trader', broker: 'zerodha', isLoggedIn: true, loginTime: null },
  })
  useSessionStore.setState({ activeSessionCount: 3 })
  setBroker({ broker_type: 'IN_stock', leverage_config: true })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  useThemeStore.setState({
    nav: 'rail',
    railExpanded: null,
    appMode: 'live',
    toggleAppMode: realToggleAppMode,
  })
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

describe('AppChrome account menu', () => {
  const originalMatchMedia = window.matchMedia
  const labels = new Map(navGroups.flatMap(({ items }) => items.map((i) => [i.href, i.label])))
  const everyPage = [...labels.values()]

  /** Answer every width query in rem as a screen this wide would. */
  function screenWidth(px: number) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => {
      const width = Number(/([\d.]+)rem/.exec(query)?.[1]) * 16
      return {
        matches: query.startsWith('(min-width') ? px >= width : px < width,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }
    })
  }

  async function openMenu() {
    await userEvent.setup().click(screen.getByRole('button', { name: 'Open user menu' }))
    return screen.findByRole('menu')
  }

  function names(menu: HTMLElement) {
    return within(menu)
      .getAllByRole('menuitem')
      .map((item) => item.textContent ?? '')
  }

  /** The pages this part of the frame links to. */
  function linked(container: HTMLElement) {
    return within(container)
      .getAllByRole('link')
      .map((link) => labels.get(link.getAttribute('href') ?? ''))
  }

  afterEach(() => {
    window.matchMedia = originalMatchMedia
  })

  it('holds only the account pages beside the rail, which lists every page', async () => {
    screenWidth(1440)
    renderChrome('/dashboard')

    expect(linked(rail())).toEqual(expect.arrayContaining(everyPage))
    expect(names(await openMenu())).toEqual(['Profile', 'API Key', 'Connected devices', 'Logout'])
  })

  it.each([
    1440, 1100, 800,
  ])('lists every page the top bar leaves out, each once, at %i', async (width) => {
    screenWidth(width)
    useThemeStore.setState({ nav: 'top' })
    renderChrome('/dashboard')
    const tabs = linked(screen.getByRole('navigation', { name: 'Pages' }))

    const menu = await openMenu()
    const pages = names(menu).filter((name) => name !== 'Logout')
    expect([...tabs, ...pages].sort()).toEqual([...everyPage].sort())
    const data = within(menu).getByRole('group', { name: 'Data' })
    expect(names(data)).toEqual(['Historify', 'Search', 'Master Contract'])
    expect(within(menu).getByRole('menuitem', { name: 'Docs' })).toHaveAttribute('target', '_blank')
  })

  it.each([
    'rail',
    'top',
  ] as const)('holds only the account pages on a phone, whose menu button lists every page (%s)', async (nav) => {
    screenWidth(390)
    useThemeStore.setState({ nav })
    renderChrome('/dashboard')

    const menu = await openMenu()
    expect(names(menu)).toEqual(['Profile', 'API Key', 'Connected devices', 'Logout'])
    fireEvent.keyDown(menu, { key: 'Escape' })

    fireEvent.click(await screen.findByRole('button', { name: 'Toggle menu' }))
    const sheet = await screen.findByRole('dialog', { name: 'Navigation Menu' })
    expect(linked(sheet)).toEqual(expect.arrayContaining(everyPage))
  })

  it('changes with the navigation style, and hides what the broker does not have', async () => {
    screenWidth(1440)
    setBroker({ broker_type: 'crypto', leverage_config: false })
    useThemeStore.setState({ nav: 'top' })
    renderChrome('/dashboard')

    const pages = names(await openMenu())
    expect(pages).toContain('Action Center')
    expect(pages).not.toContain('Holdings')
    expect(pages).not.toContain('Leverage')

    act(() => useThemeStore.setState({ nav: 'rail' }))
    expect(names(await openMenu())).toEqual(['Profile', 'API Key', 'Connected devices', 'Logout'])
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
    // The entries and Docs. Folded, the logo is the button that opens the rail.
    expect(within(rail()).getAllByRole('link')).toHaveLength(
      navItems.length + profileMenuItems.length + 1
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

  it('shows the logo as a link to the dashboard while the rail is open', () => {
    useThemeStore.setState({ railExpanded: true })
    renderChrome('/positions')

    expect(within(rail()).getByRole('link', { name: 'OpenAlgo' })).toHaveAttribute(
      'href',
      '/dashboard'
    )
  })

  it('stays on the page when the folded logo is double clicked', () => {
    renderChrome('/positions')

    // The rail compares event timestamps. Rendering and querying the link can
    // take longer than the double-click window on a busy runner.
    function clickAt(element: HTMLElement, timeStamp: number) {
      const click = createEvent.click(element)
      Object.defineProperty(click, 'timeStamp', { value: timeStamp })
      fireEvent(element, click)
    }

    clickAt(screen.getByRole('button', { name: 'Expand navigation' }), 1000)
    // The logo's link is now where the pointer is.
    clickAt(within(rail()).getByRole('link', { name: 'OpenAlgo' }), 1499)
    expect(screen.getByRole('banner')).toHaveTextContent('Positions')

    clickAt(within(rail()).getByRole('link', { name: 'OpenAlgo' }), 1500)
    expect(screen.getByRole('banner')).toHaveTextContent('Dashboard')
  })

  it('keeps the keyboard on the toggle, so a second press undoes the first', async () => {
    const user = userEvent.setup()
    renderChrome('/dashboard')

    screen.getByRole('button', { name: 'Expand navigation' }).focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Collapse navigation' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(rail()).toHaveAttribute('data-state', 'collapsed')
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
    // Tradebook is not in the bottom bar, so it is reached from here.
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

describe('AppChrome phone sheet mode switch', () => {
  async function openSheet() {
    const user = userEvent.setup()
    renderChrome('/orderbook')
    await user.click(screen.getByRole('button', { name: 'Menu' }))
    return screen.findByRole('dialog', { name: 'Navigation Menu' })
  }

  it('confirms the switch into Analyze mode and warns 2 seconds later', async () => {
    const toggleAppMode = vi.fn(async () => {
      useThemeStore.setState({ appMode: 'analyzer' })
      return { success: true }
    })
    useThemeStore.setState({ toggleAppMode })
    const sheet = await openSheet()

    vi.useFakeTimers()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Switch to Analyze mode' }))
    await act(async () => {
      await Promise.resolve()
    })

    expect(toggleAppMode).toHaveBeenCalledTimes(1)
    expect(showToast.success).toHaveBeenCalledWith('Switched to Analyze mode')
    act(() => {
      vi.advanceTimersByTime(1999)
    })
    expect(showToast.warning).not.toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(showToast.warning).toHaveBeenCalledWith(
      'Analyzer (Sandbox) mode is for testing purposes only',
      undefined,
      { duration: 10000 }
    )
    expect(showToast.error).not.toHaveBeenCalled()
  })

  it.each([
    ['the reason the store gives', 'Could not reach the server', 'Could not reach the server'],
    ['the fallback words when the store gives none', undefined, 'Failed to toggle mode'],
  ])('shows %s when the switch fails', async (_case, message, shown) => {
    useThemeStore.setState({ toggleAppMode: vi.fn(async () => ({ success: false, message })) })
    const sheet = await openSheet()

    fireEvent.click(within(sheet).getByRole('button', { name: 'Switch to Analyze mode' }))

    await waitFor(() => expect(showToast.error).toHaveBeenCalledWith(shown))
    expect(showToast.success).not.toHaveBeenCalled()
    expect(showToast.warning).not.toHaveBeenCalled()
  })
})

describe('AppChrome status strip', () => {
  it('shows the broker, sessions, version and copyright', async () => {
    const fetchMock = stubServer('2.0.4.2')
    renderChrome('/dashboard')

    const strip = screen.getByRole('contentinfo')
    expect(within(strip).getByText('zerodha')).toBeInTheDocument()
    expect(within(strip).getByText('3 sessions')).toBeInTheDocument()
    expect(await within(strip).findByText('v2.0.4.2')).toBeInTheDocument()
    expect(within(strip).getByText('Copyright 2026')).toBeInTheDocument()
    expect(appInfoRequests(fetchMock)).toHaveLength(1)
  })

  it("takes the version from /auth/app-info, never from the update badge's reply", async () => {
    const fetchMock = stubServer('2.0.4.2')
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(UPDATE_STATUS_KEY, {
      enabled: true,
      current_version: '9.9.9.9',
      update: null,
    })
    renderChrome('/dashboard', {}, client)

    const strip = screen.getByRole('contentinfo')
    expect(await within(strip).findByText('v2.0.4.2')).toBeInTheDocument()
    expect(within(strip).queryByText('v9.9.9.9')).not.toBeInTheDocument()
    expect(appInfoRequests(fetchMock)).toEqual([['/auth/app-info']])
  })

  it('sends no app-info request and shows no version in a full-screen page frame', async () => {
    const fetchMock = stubServer('2.0.4.2')
    renderChrome('/agent', { fill: true })

    const strip = screen.getByRole('contentinfo')
    expect(within(strip).getByText('zerodha')).toBeInTheDocument()
    await act(async () => {
      await Promise.resolve()
    })
    expect(appInfoRequests(fetchMock)).toHaveLength(0)
    expect(within(strip).queryByText(/^v\d/)).not.toBeInTheDocument()
  })
})

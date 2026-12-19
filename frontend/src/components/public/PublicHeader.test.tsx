import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it } from 'vitest'
import { useThemeStore } from '@/stores/themeStore'
import { PublicHeader } from './PublicHeader'
import type { PublicPage } from './publicLinks'

function renderHeader(page: PublicPage) {
  return render(
    <MemoryRouter initialEntries={[page === 'home' ? '/' : `/${page}`]}>
      <PublicHeader page={page} />
    </MemoryRouter>
  )
}

describe('PublicHeader', () => {
  beforeEach(() => {
    useThemeStore.setState({ mode: 'light', appMode: 'live' })
  })

  it('lists Home, FAQ, Varsity, Community, Roadmap and Docs on Home, with Home current', () => {
    renderHeader('home')

    for (const name of ['Home', 'FAQ', 'Varsity', 'Community', 'Roadmap', 'Docs']) {
      expect(screen.getByRole('link', { name })).toBeInTheDocument()
    }
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'FAQ' })).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('link', { name: 'Varsity' })).toHaveAttribute(
      'href',
      'https://www.openalgo.in/learn'
    )
  })

  it('leaves Varsity out on FAQ, as the FAQ header always has, and marks FAQ current', () => {
    renderHeader('faq')

    expect(screen.queryByRole('link', { name: 'Varsity' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'FAQ' })).toHaveAttribute('aria-current', 'page')
  })

  it('marks Download current on the Download page and underlines no other link', () => {
    renderHeader('download')

    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('link', { name: 'FAQ' })).not.toHaveAttribute('aria-current')
    expect(screen.queryByRole('link', { name: 'Varsity' })).not.toBeInTheDocument()
  })

  it('switches light and dark in Live mode', async () => {
    const user = userEvent.setup()
    renderHeader('home')

    await user.click(screen.getByRole('button', { name: 'Switch to dark mode' }))

    expect(useThemeStore.getState().mode).toBe('dark')
    expect(screen.getByRole('button', { name: 'Switch to light mode' })).toBeEnabled()
  })

  it('locks the light and dark switch in Analyze mode, where it never applied', () => {
    useThemeStore.setState({ mode: 'dark', appMode: 'analyzer' })
    renderHeader('home')

    expect(screen.getByRole('button', { name: 'Switch to light mode' })).toBeDisabled()
  })

  it('opens the menu with Download and closes it when a page is chosen', async () => {
    const user = userEvent.setup()
    renderHeader('faq')

    await user.click(screen.getByRole('button', { name: 'Open menu' }))
    const sheet = screen.getByRole('dialog', { name: 'Navigation Menu' })

    expect(within(sheet).getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/download'
    )
    expect(within(sheet).getByRole('link', { name: 'FAQ' })).toHaveAttribute('aria-current', 'page')
    expect(within(sheet).queryByRole('link', { name: 'Varsity' })).not.toBeInTheDocument()

    await user.click(within(sheet).getByRole('link', { name: 'Home' }))
    expect(screen.queryByRole('dialog', { name: 'Navigation Menu' })).not.toBeInTheDocument()
  })
})

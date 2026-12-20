import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Download from './Download'

const WINDOWS_CHROME =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

function renderDownload() {
  return render(
    <MemoryRouter>
      <Download />
    </MemoryRouter>
  )
}

describe('Download', () => {
  beforeEach(() => {
    vi.spyOn(window.navigator, 'userAgent', 'get').mockReturnValue(WINDOWS_CHROME)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('opens with the header Home and FAQ open with, Download marked current', () => {
    renderDownload()

    const header = screen.getByRole('banner')
    expect(within(header).getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/')
    expect(within(header).getByRole('link', { name: 'FAQ' })).toHaveAttribute('href', '/faq')
    expect(within(header).getByRole('link', { name: 'Download' })).toHaveAttribute(
      'aria-current',
      'page'
    )
  })

  it('keeps every way to use OpenAlgo, with the Play and TV links', () => {
    renderDownload()

    const ways = screen.getByText('Ways to use OpenAlgo').nextElementSibling
    if (!(ways instanceof HTMLElement)) throw new Error('the ways list is missing')
    expect(
      within(ways)
        .getAllByRole('term')
        .map((term) => term.textContent)
    ).toEqual(['OpenAlgo web', 'OpenAlgo Desktop', 'Android', 'Android TV', 'iOS'])
    expect(within(ways).getByRole('link', { name: 'Google Play' })).toHaveAttribute(
      'href',
      'https://play.google.com/store/apps/details?id=in.openalgo.mobile'
    )
    expect(within(ways).getByRole('link', { name: 'How to install' })).toHaveAttribute(
      'href',
      'https://docs.openalgo.in/trading-platform/tv-app'
    )
    expect(
      screen.getByText(
        'Connects to all 40 brokers of OpenAlgo web, Indian brokers and crypto exchanges alike.'
      )
    ).toBeInTheDocument()
  })

  it('makes only the first OpenAlgo Desktop download for this computer the primary', async () => {
    const user = userEvent.setup()
    renderDownload()

    const desktop = document.getElementById('openalgo-desktop')
    if (!desktop) throw new Error('the OpenAlgo Desktop section is missing')
    await user.click(within(desktop).getByRole('tab', { name: 'macOS' }))

    const buttons = within(desktop).getAllByRole('link', { name: 'Download DMG' })
    expect(buttons.map((button) => button.getAttribute('data-variant'))).toEqual([
      'default',
      'secondary',
    ])
    const companions = screen
      .getAllByRole('link', { name: /^Download / })
      .filter((link) => !desktop.contains(link))
    expect(companions.length).toBeGreaterThan(0)
    expect(companions.every((link) => link.getAttribute('data-variant') === 'secondary')).toBe(true)
  })
})

import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Home from './Home'

function renderHome() {
  return render(
    <MemoryRouter>
      <Home />
    </MemoryRouter>
  )
}

describe('Home', () => {
  beforeEach(() => {
    // The footer asks for the version; a signed-out visitor gets no reply worth showing.
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401, json: () => ({}) }))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('keeps the approved hero copy', () => {
    renderHome()

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'Your PersonalTrading Platform'
    )
    expect(
      screen.getByText(
        'A modern, self-hosted trading terminal built for the next decade. Open source and community driven.'
      )
    ).toBeInTheDocument()
    expect(
      screen.getByText('Chart, trade and automate across 40 brokers, with AI agents built in.')
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Login' })).toHaveAttribute('href', '/login')
  })

  it('lists the integrations in their five groups and order', () => {
    renderHome()

    const list = screen.getByRole('heading', { name: 'Integrates With' }).nextElementSibling
    if (!(list instanceof HTMLElement)) throw new Error('the integrations list is missing')
    const groups = within(list)
      .getAllByRole('term')
      .map((term) => term.textContent)
    expect(groups).toEqual(['Trading platforms', 'SDK', 'Digital assistants', 'Agents', 'Alerts'])

    const names = within(list)
      .getAllByRole('definition')
      .map((definition) =>
        within(definition)
          .getAllByRole('listitem')
          .map((item) => item.textContent)
      )
    expect(names).toEqual([
      [
        'Amibroker',
        'TradingView',
        'GoCharting',
        'MetaTrader',
        'NinjaTrader',
        'ChartInk',
        'Excel',
        'Google Sheets',
      ],
      ['Python', 'Node.js', 'Java', '.NET', 'Go', 'Rust', 'R', 'MATLAB', 'MQL5', 'NinjaScript'],
      ['OpenClaw', 'Hermes Agent', 'GrokBot', 'N8N', 'OpenBot', 'OpenMausBot'],
      ['Claude Code', 'OpenCode', 'Codex', 'Antigravity', 'Grok Build'],
      ['Telegram', 'WhatsApp', 'Slack', 'Discord'],
    ])
  })
})

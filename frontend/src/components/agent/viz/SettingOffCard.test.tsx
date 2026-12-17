import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { describe, expect, it } from 'vitest'
import { viewForSettings } from '@/lib/agent/panelPages'
import { SettingOffCard } from './SettingOffCard'
import { VizBlock } from './VizBlock'

const TRADING = {
  switch: 'trading',
  ability: 'Placing orders',
  name: 'Let the agent place orders',
  where: 'Agent settings, Trading',
  path: '/agent/config/trading',
}
const BOT_TRADING = {
  switch: 'bot_trading',
  ability: 'Placing orders for this bot',
  name: 'May place orders',
  where: "this bot's settings",
  path: '/agent?bot=7&settings=details',
}

function Where() {
  const location = useLocation()
  return <output data-testid="where">{location.pathname + location.search}</output>
}

function renderAt(at: string, spec: Record<string, unknown>) {
  render(
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route
          path="*"
          element={
            <>
              <SettingOffCard spec={spec} />
              <Where />
            </>
          }
        />
      </Routes>
    </MemoryRouter>
  )
}

describe('SettingOffCard', () => {
  it('names the switch and where it is, and its button opens that page', () => {
    renderAt('/agent/c/12', TRADING)
    expect(screen.getByTestId('setting-off-card')).toHaveTextContent(
      'Placing orders is off. Turn on Let the agent place orders in Agent settings, Trading.'
    )
    expect(screen.getByRole('link', { name: 'Open Agent settings, Trading' })).toHaveAttribute(
      'href',
      '/agent/config/trading'
    )
  })

  it("opens a bot's own switch over the chat on screen", () => {
    renderAt('/agent/c/12', BOT_TRADING)
    expect(screen.getByRole('link', { name: "Open this bot's settings" })).toHaveAttribute(
      'href',
      '/agent/c/12?settings=details'
    )
  })

  it("opens a bot's Commands page over the chat on screen", () => {
    renderAt('/agent/c/12', {
      switch: 'bot_command_level',
      ability: 'Running commands in a container below Full access',
      name: 'Full access',
      where: "this bot's settings",
      path: '/agent?bot=7&settings=commands',
    })
    expect(screen.getByRole('link', { name: "Open this bot's settings" })).toHaveAttribute(
      'href',
      '/agent/c/12?settings=commands'
    )
  })

  const CHAT_LEVEL = {
    switch: 'chat_level',
    ability: 'Running commands in a container below Full access',
    name: 'Full access',
    where: 'this chat',
    path: '/agent/c/12',
  }

  it("opens a chat's own level on the Agent page from the /trading panel", () => {
    renderAt('/trading', CHAT_LEVEL)
    expect(screen.getByTestId('setting-off-card')).toHaveTextContent(
      'Running commands in a container below Full access is off. Turn on Full access in this chat.'
    )
    expect(screen.getByRole('link', { name: 'Open this chat on the Agent page' })).toHaveAttribute(
      'href',
      '/agent/c/12'
    )
  })

  it("names a chat's own level with no button on that chat, where its menu is", () => {
    renderAt('/agent/c/12', CHAT_LEVEL)
    expect(screen.getByTestId('setting-off-card')).toHaveTextContent(
      'Turn on Full access in this chat.'
    )
    expect(screen.queryByRole('link')).toBeNull()
    renderAt('/agent/c/12', { ...CHAT_LEVEL, path: '' })
    expect(screen.getAllByTestId('setting-off-card')).toHaveLength(2)
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('draws nothing for a page outside the agent settings, or with no path', () => {
    renderAt('/agent/c/12', { ...TRADING, path: 'https://evil.test/agent/config/trading' })
    expect(screen.queryByTestId('setting-off-card')).toBeNull()
    renderAt('/agent/c/12', { ...TRADING, path: undefined })
    expect(screen.queryByTestId('setting-off-card')).toBeNull()
  })

  it('is drawn by VizBlock without a save button', () => {
    render(
      <MemoryRouter>
        <VizBlock
          item={{ kind: 'setting_off', spec: TRADING, title: 'Placing orders', source: '', at: 0 }}
        />
      </MemoryRouter>
    )
    expect(screen.getByTestId('setting-off-card')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save/i })).toBeNull()
  })
})

describe('viewForSettings', () => {
  it('opens the details tab, or the tools, connectors and commands pages over it', () => {
    expect(viewForSettings('details')).toEqual({ tab: 'details', pages: [] })
    expect(viewForSettings('tools')).toEqual({ tab: 'details', pages: ['tools'] })
    expect(viewForSettings('connectors')).toEqual({ tab: 'details', pages: ['connectors'] })
    expect(viewForSettings('commands')).toEqual({ tab: 'details', pages: ['commands'] })
    expect(viewForSettings('history')).toBeNull()
    expect(viewForSettings(null)).toBeNull()
  })
})

import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'
import { viewForSettings } from '@/lib/agent/panelPages'
import { SettingOffCard } from './SettingOffCard'

const SKILL_OFF = {
  switch: 'skill',
  skill: 'openscript',
  bot: 'Desk',
  ability: 'The OpenScript skill',
  name: 'OpenScript',
  where: "Desk's Skills settings",
  path: '/agent?bot=7&settings=skills',
}

function renderAt(at: string, spec: Record<string, unknown>) {
  render(
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route path="*" element={<SettingOffCard spec={spec} />} />
      </Routes>
    </MemoryRouter>
  )
}

describe('the card for a skill that is off', () => {
  it("names the skill and the bot, and opens that bot's Skills page over the chat", () => {
    renderAt('/agent/c/12?bot=7', SKILL_OFF)

    expect(screen.getByTestId('setting-off-card')).toHaveTextContent(
      "The OpenScript skill is off. Turn on OpenScript in Desk's Skills settings."
    )
    expect(screen.getByRole('link', { name: "Open Desk's Skills settings" })).toHaveAttribute(
      'href',
      '/agent/c/12?bot=7&settings=skills'
    )
  })

  it("goes to the agent page from the Trading page's panel, for the built-in bot", () => {
    renderAt('/trading', {
      ...SKILL_OFF,
      bot: 'OpenAlgo',
      where: "OpenAlgo's Skills settings",
      path: '/agent?settings=skills',
    })

    expect(screen.getByRole('link', { name: "Open OpenAlgo's Skills settings" })).toHaveAttribute(
      'href',
      '/agent?settings=skills'
    )
  })

  it('opens the Skills page over the details tab', () => {
    expect(viewForSettings('skills')).toEqual({ tab: 'details', pages: ['skills'] })
  })
})

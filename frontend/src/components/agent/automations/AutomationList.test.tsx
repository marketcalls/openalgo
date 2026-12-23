import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { SendPlaces } from '@/api/agent'
import { routine } from '@/test/automationFixtures'
import { AutomationList } from './AutomationList'

function listed(name: string, send_places?: SendPlaces) {
  const options = {
    web_search: true,
    trading_enabled: false,
    send_to: ['slack' as const],
    send_places,
  }
  return routine(name === 'Lost' ? 1 : 2, { name, options })
}

describe('AutomationList', () => {
  it('says in the row itself that nothing is sent to a Slack whose place is not on record', () => {
    const nothing = vi.fn()
    render(
      <AutomationList
        routines={[listed('Lost'), listed('Desk', { slack: 'webhook' })]}
        openId={null}
        refusals={{}}
        switchOf={() => true}
        switching={() => false}
        onOpen={nothing}
        onToggle={nothing}
        onRun={nothing}
        onEdit={nothing}
        onDelete={nothing}
      />
    )

    const [lost, desk] = screen.getAllByRole('listitem')
    expect(within(lost).getByText(/^Nothing is sent to Slack:/)).toHaveTextContent(
      'Turn Slack off in Also send to, save, then turn it on again.'
    )
    expect(within(desk).queryByText(/Nothing is sent/)).not.toBeInTheDocument()
  })
})

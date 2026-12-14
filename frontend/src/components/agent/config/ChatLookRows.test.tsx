import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { COLOR_USER_BUBBLES_TITLE, ColorUserBubblesRow } from './ColorUserBubblesRow'
import { SHOW_TOOL_CALLS_TITLE, ShowToolCallsRow } from './ShowToolCallsRow'

const settingsApi = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...settingsApi,
}))

function renderRow(row: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{row}</QueryClientProvider>)
}

describe('the chat look switches', () => {
  beforeEach(() => {
    settingsApi.getSettings.mockReset()
    settingsApi.updateSettings.mockReset()
  })

  it('reads tool calls off on a fresh install and switches them on', async () => {
    const stored = { show_tool_calls: false }
    settingsApi.getSettings.mockImplementation(async () => ({
      status: 'success',
      data: { ...stored },
    }))
    settingsApi.updateSettings.mockImplementation(async (values: { show_tool_calls: boolean }) => {
      stored.show_tool_calls = values.show_tool_calls
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow(<ShowToolCallsRow />)

    const control = await screen.findByRole('switch', { name: SHOW_TOOL_CALLS_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).not.toBeChecked()
    await user.click(control)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ show_tool_calls: true })
    await waitFor(() => expect(control).toBeChecked())
  })

  it("reads the bot's colour on when the reply does not carry it, and switches it off", async () => {
    settingsApi.getSettings.mockResolvedValue({ status: 'success', data: {} })
    settingsApi.updateSettings.mockResolvedValue({ color_user_bubbles: false })
    const user = userEvent.setup()
    renderRow(<ColorUserBubblesRow />)

    const control = await screen.findByRole('switch', { name: COLOR_USER_BUBBLES_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).toBeChecked()
    await user.click(control)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ color_user_bubbles: false })
  })
})

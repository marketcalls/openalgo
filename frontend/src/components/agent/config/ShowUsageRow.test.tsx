import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { SHOW_USAGE_TITLE, ShowUsageRow } from './ShowUsageRow'

const settingsApi = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...settingsApi,
}))

function renderRow() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ShowUsageRow />
    </QueryClientProvider>
  )
}

describe('the token usage switch', () => {
  beforeEach(() => {
    settingsApi.getSettings.mockReset()
    settingsApi.updateSettings.mockReset()
  })

  it('reads off on a fresh install and switches on', async () => {
    const stored = { show_usage: false }
    settingsApi.getSettings.mockImplementation(async () => ({
      status: 'success',
      data: { ...stored },
    }))
    settingsApi.updateSettings.mockImplementation(async (values: { show_usage: boolean }) => {
      stored.show_usage = values.show_usage
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('switch', { name: SHOW_USAGE_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).not.toBeChecked()
    await user.click(control)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ show_usage: true })
    await waitFor(() => expect(control).toBeChecked())
  })

  it('reads off when the setting is missing from the reply', async () => {
    settingsApi.getSettings.mockResolvedValue({ status: 'success', data: {} })
    renderRow()

    const control = await screen.findByRole('switch', { name: SHOW_USAGE_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).not.toBeChecked()
  })
})

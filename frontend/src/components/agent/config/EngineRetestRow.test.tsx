import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { EngineRetestRow } from './EngineRetestRow'

const TITLE = 'Re-test engines automatically after they update'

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
      <EngineRetestRow />
    </QueryClientProvider>
  )
}

describe('the engine re-test switch', () => {
  beforeEach(() => {
    settingsApi.getSettings.mockReset()
    settingsApi.updateSettings.mockReset()
  })

  it('reads on as the server sends it and switches off', async () => {
    const stored = { engine_retest: true }
    settingsApi.getSettings.mockImplementation(async () => ({
      status: 'success',
      data: { ...stored },
    }))
    settingsApi.updateSettings.mockImplementation(async (values: { engine_retest: boolean }) => {
      stored.engine_retest = values.engine_retest
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('switch', { name: TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).toBeChecked()
    await user.click(control)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ engine_retest: false })
    await waitFor(() => expect(control).not.toBeChecked())
    expect(screen.getByText(/Off, the engine waits until you press Test/)).toBeVisible()
  })
})

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { QUICK_MODEL_TITLE, QuickModelRow } from './QuickModelRow'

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
      <QuickModelRow />
    </QueryClientProvider>
  )
}

describe('the quick model switch', () => {
  beforeEach(() => {
    settingsApi.getSettings.mockReset()
    settingsApi.updateSettings.mockReset()
  })

  it('reads off on a fresh install and switches on with one click', async () => {
    const stored = { quick_model: false }
    settingsApi.getSettings.mockImplementation(async () => ({
      status: 'success',
      data: { ...stored },
    }))
    settingsApi.updateSettings.mockImplementation(async (values: { quick_model: boolean }) => {
      stored.quick_model = values.quick_model
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('switch', { name: QUICK_MODEL_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).not.toBeChecked()
    expect(screen.getByText('Off')).toBeInTheDocument()
    await user.click(control)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ quick_model: true })
    await waitFor(() => expect(control).toBeChecked())
    expect(screen.getByText('On')).toBeInTheDocument()
  })

  it('says when the setting could not be read, and offers no switch to act on it', async () => {
    settingsApi.getSettings.mockRejectedValue(new Error('Could not reach OpenAlgo'))
    renderRow()

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach OpenAlgo')
    expect(screen.getByText('Unknown')).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: QUICK_MODEL_TITLE })).toBeDisabled()
  })

  it('says that orders stay on the chosen model', async () => {
    settingsApi.getSettings.mockResolvedValue({ status: 'success', data: { quick_model: true } })
    renderRow()

    expect(await screen.findByText('On')).toBeInTheDocument()
    expect(
      screen.getByText(/Anything that could place an order stays on the model you chose/)
    ).toBeInTheDocument()
  })
})

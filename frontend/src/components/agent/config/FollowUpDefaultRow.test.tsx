import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { FOLLOW_UP_DEFAULT_TITLE, FollowUpDefaultRow } from './FollowUpDefaultRow'

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

function renderRow() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <FollowUpDefaultRow />
    </QueryClientProvider>
  )
}

describe('what Enter does while a bot works', () => {
  beforeEach(() => {
    api.getSettings.mockReset()
    api.updateSettings.mockReset()
  })

  it('steers by default and saves queue when the trader picks it', async () => {
    const stored = { follow_up_default: 'steer' }
    api.getSettings.mockImplementation(async () => ({ status: 'success', data: { ...stored } }))
    api.updateSettings.mockImplementation(async (values: { follow_up_default: string }) => {
      stored.follow_up_default = values.follow_up_default
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('combobox', { name: FOLLOW_UP_DEFAULT_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    expect(control).toHaveTextContent('Steer into the running turn')
    expect(screen.getByText('Enter: Steer now')).toBeInTheDocument()
    await user.click(control)
    await user.click(screen.getByRole('option', { name: 'Queue for after it' }))

    expect(api.updateSettings).toHaveBeenCalledWith({ follow_up_default: 'queue' })
    await waitFor(() => expect(screen.getByText('Enter: Queue')).toBeInTheDocument())
  })

  it('says the server refused the choice', async () => {
    api.getSettings.mockResolvedValue({ status: 'success', data: { follow_up_default: 'steer' } })
    api.updateSettings.mockRejectedValue(new Error('follow_up_default must be steer or queue'))
    const user = userEvent.setup()
    renderRow()

    const control = await screen.findByRole('combobox', { name: FOLLOW_UP_DEFAULT_TITLE })
    await waitFor(() => expect(control).toBeEnabled())
    await user.click(control)
    await user.click(screen.getByRole('option', { name: 'Queue for after it' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('must be steer or queue')
  })
})

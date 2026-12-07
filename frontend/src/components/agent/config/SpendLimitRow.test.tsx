import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { SPEND_LIMIT_TITLE, SpendLimitRow } from './SpendLimitRow'
import { spendStatus } from './settingsStatus'

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  getUsage: vi.fn(),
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
      <SpendLimitRow />
    </QueryClientProvider>
  )
}

function month(spent: number, unpriced = 0) {
  return { month: '2026-12', spent_usd: spent, unpriced }
}

describe('the monthly spend limit', () => {
  beforeEach(() => {
    api.getSettings.mockReset()
    api.getUsage.mockReset()
    api.updateSettings.mockReset()
  })

  it('is off on a fresh install, shows the month, and sets a limit', async () => {
    const stored = { monthly_spend_limit_usd: '0.00' }
    api.getSettings.mockImplementation(async () => ({ data: { ...stored } }))
    api.getUsage.mockResolvedValue(month(3.2))
    api.updateSettings.mockImplementation(async (values: { monthly_spend_limit_usd: string }) => {
      stored.monthly_spend_limit_usd = Number(values.monthly_spend_limit_usd).toFixed(2)
      return { ...stored }
    })
    const user = userEvent.setup()
    renderRow()

    expect(await screen.findByText('Off. $3.20 spent this month')).toBeInTheDocument()
    const input = screen.getByLabelText(`${SPEND_LIMIT_TITLE} in US dollars`)
    await waitFor(() => expect(input).toBeEnabled())
    expect(input).toHaveValue(null)
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()

    await user.type(input, '25')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateSettings).toHaveBeenCalledWith({ monthly_spend_limit_usd: '25' })
    expect(await screen.findByText('$3.20 of $25.00 this month')).toBeInTheDocument()
    expect(input).toHaveValue(25)
  })

  it('takes the limit off when the box is emptied', async () => {
    api.getSettings.mockResolvedValue({ data: { monthly_spend_limit_usd: '10.00' } })
    api.getUsage.mockResolvedValue(month(4))
    api.updateSettings.mockResolvedValue({ monthly_spend_limit_usd: '0.00' })
    const user = userEvent.setup()
    renderRow()

    const input = await screen.findByDisplayValue('10.00')
    await user.clear(input)
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.updateSettings).toHaveBeenCalledWith({ monthly_spend_limit_usd: '0' })
  })

  it('says how many answers had no price and so are not counted', async () => {
    api.getSettings.mockResolvedValue({ data: { monthly_spend_limit_usd: '10.00' } })
    api.getUsage.mockResolvedValue(month(1, 2))
    renderRow()

    expect(
      await screen.findByText(
        '2 answers this month used a model with no published price, so they are not counted.'
      )
    ).toBeInTheDocument()
  })

  it('says when the limit could not be read, and offers nothing to change', async () => {
    api.getSettings.mockRejectedValue(new Error('Could not reach OpenAlgo'))
    api.getUsage.mockResolvedValue(month(0))
    renderRow()

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reach OpenAlgo')
    expect(screen.getByText('Unknown')).toBeInTheDocument()
    expect(screen.getByLabelText(`${SPEND_LIMIT_TITLE} in US dollars`)).toBeDisabled()
  })
})

describe('spendStatus', () => {
  it('marks a reached limit for attention and one with room as ready', () => {
    expect(spendStatus(10, 10)).toEqual({ tone: 'attention', text: '$10.00 of $10.00 this month' })
    expect(spendStatus(10, 2.5)).toEqual({ tone: 'ready', text: '$2.50 of $10.00 this month' })
  })

  it('names the limit alone before the month is read', () => {
    expect(spendStatus(1200, undefined)).toEqual({ tone: null, text: '$1,200.00 a month' })
    expect(spendStatus(0, undefined)).toEqual({ tone: null, text: 'Off' })
  })
})

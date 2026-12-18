import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  listing: { getUnderlyings: vi.fn(), getExpiries: vi.fn() },
  surface: { getSurfaceData: vi.fn() },
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('@/api/oi-profile', () => ({ oiProfileApi: mocks.listing }))
vi.mock('@/api/vol-surface', () => ({ volSurfaceApi: mocks.surface }))
vi.mock('@/lib/Plot3D', () => ({ default: () => null }))
vi.mock('@/utils/toast', () => ({ showToast: mocks.toast }))
vi.mock('@/hooks/useSupportedExchanges', () => {
  const exchanges = [{ value: 'MCX', label: 'MCX' }]
  const value = {
    toolsFnoExchanges: exchanges,
    defaultToolsFnoExchange: 'MCX',
    defaultUnderlyings: { MCX: ['CRUDEOIL'] },
  }
  return { useSupportedExchanges: () => value }
})

const NOVEMBER_ONLY = {
  underlying: 'CRUDEOIL',
  underlying_ltp: 9300,
  atm_strike: 9300,
  strikes: [9250, 9300, 9350],
  expiries: [{ date: '17NOV26', dte: 36 }],
  surface: [[30, 30, 30]],
}

async function loadSurface(): Promise<void> {
  const { default: VolSurface } = await import('./VolSurface')
  render(<VolSurface />)
  const load = screen.getByRole('button', { name: 'Load Surface' })
  await waitFor(() => expect(load).toBeEnabled())
  fireEvent.click(load)
  await screen.findByText('Expiries: 1')
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.listing.getUnderlyings.mockResolvedValue({ status: 'success', underlyings: ['CRUDEOIL'] })
  mocks.listing.getExpiries.mockResolvedValue({
    status: 'success',
    expiries: ['17-NOV-26', '16-DEC-26'],
  })
})

describe('Vol Surface', () => {
  it('says which expiry the surface leaves out, and why', async () => {
    const note = 'The surface leaves out 16DEC26 (CRUDEOIL18DEC26FUT returned no price).'
    mocks.surface.getSurfaceData.mockResolvedValue({
      status: 'success',
      message: note,
      data: NOVEMBER_ONLY,
    })

    await loadSurface()

    expect(mocks.surface.getSurfaceData).toHaveBeenCalledWith({
      underlying: 'CRUDEOIL',
      exchange: 'MCX',
      expiry_dates: ['17NOV26', '16DEC26'],
      strike_count: 40,
    })
    expect(mocks.toast.warning).toHaveBeenCalledWith(note)
    expect(mocks.toast.error).not.toHaveBeenCalled()
  })

  it('warns of nothing when every expiry is drawn', async () => {
    mocks.surface.getSurfaceData.mockResolvedValue({ status: 'success', data: NOVEMBER_ONLY })

    await loadSurface()

    expect(mocks.toast.warning).not.toHaveBeenCalled()
  })
})

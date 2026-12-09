import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { niftyOptionsApi } from '@/api/niftyOptions'
import NiftyOptions from './NiftyOptions'

vi.mock('@/api/niftyOptions', () => ({
  niftyOptionsApi: {
    getStatus: vi.fn(),
    getScripts: vi.fn(),
    getLogContent: vi.fn(),
    updateConfig: vi.fn(),
    start: vi.fn(),
    pause: vi.fn(),
    stop: vi.fn(),
    squareOff: vi.fn(),
    runBacktest: vi.fn(),
  },
}))

describe('NiftyOptions destination status', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(niftyOptionsApi.getStatus).mockRejectedValue(new Error('status unavailable'))
    vi.mocked(niftyOptionsApi.getScripts).mockResolvedValue([])
  })

  it('does not present an unknown destination as Sandbox or allow starting', async () => {
    render(<NiftyOptions />)

    expect(await screen.findByText('MODE UNKNOWN')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The current trading destination could not be verified.'
    )
    expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled()
  })
})

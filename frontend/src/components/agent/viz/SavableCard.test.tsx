import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'

const harness = vi.hoisted(() => ({ html2canvas: vi.fn(), toastError: vi.fn() }))
vi.mock('html2canvas-pro', () => ({ default: harness.html2canvas }))
vi.mock('@/utils/toast', () => ({ showToast: { error: harness.toastError, success: vi.fn() } }))

import { SavableCard } from './SavableCard'
import { VizBlock } from './VizBlock'

const capture = {
  width: 400,
  height: 200,
  toBlob: (done: (blob: Blob) => void, type: string) => done(new Blob(['png'], { type })),
  toDataURL: () => `data:image/jpeg;base64,${btoa('\xff\xd8\xff\xd9')}`,
}

let saved: Array<{ name: string; type: string }>

beforeEach(() => {
  saved = []
  const blobs = new Map<string, Blob>()
  Object.assign(URL, {
    createObjectURL: vi.fn((blob: Blob) => {
      const url = `blob:${blobs.size}`
      blobs.set(url, blob)
      return url
    }),
    revokeObjectURL: vi.fn(),
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    saved.push({ name: this.download, type: blobs.get(this.href)?.type ?? '' })
  })
  harness.html2canvas.mockResolvedValue(capture)
})

afterEach(() => {
  vi.restoreAllMocks()
  harness.html2canvas.mockReset()
  harness.toastError.mockReset()
  const url = URL as unknown as Record<string, unknown>
  delete url.createObjectURL
  delete url.revokeObjectURL
})

async function choose(item: string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Save this card' }))
  await user.click(await screen.findByRole('menuitem', { name: item }))
}

describe('SavableCard', () => {
  it('saves the card as a PNG named for it', async () => {
    render(
      <SavableCard name="NIFTY payoff">
        <p>payoff</p>
      </SavableCard>
    )

    await choose('Save as PNG')

    await waitFor(() => expect(saved).toHaveLength(1))
    expect(saved[0].name).toMatch(/^openalgo-nifty-payoff-\d{4}-\d{2}-\d{2}-\d{6}\.png$/)
    expect(saved[0].type).toBe('image/png')
    const [target] = harness.html2canvas.mock.calls[0] as [HTMLElement]
    expect(target.textContent).toContain('payoff')
  })

  it('saves the card as a PDF', async () => {
    render(
      <SavableCard name="candles">
        <p>chart</p>
      </SavableCard>
    )

    await choose('Save as PDF')

    await waitFor(() => expect(saved).toHaveLength(1))
    expect(saved[0].name).toMatch(/^openalgo-candles-.*\.pdf$/)
    expect(saved[0].type).toBe('application/pdf')
  })

  it('says so when the card cannot be drawn', async () => {
    harness.html2canvas.mockRejectedValue(new Error('tainted canvas'))
    render(
      <SavableCard name="card">
        <p>chart</p>
      </SavableCard>
    )

    await choose('Save as PNG')

    await waitFor(() =>
      expect(harness.toastError).toHaveBeenCalledWith('This card could not be saved.')
    )
    expect(saved).toEqual([])
    expect(screen.getByRole('button', { name: 'Save this card' })).toBeEnabled()
  })

  it('offers nothing while the card is still being written', () => {
    render(
      <SavableCard name="card" writing>
        <p>chart</p>
      </SavableCard>
    )

    expect(screen.queryByRole('button', { name: 'Save this card' })).not.toBeInTheDocument()
  })
})

describe('VizBlock', () => {
  it('gives a card it cannot draw no save control either', () => {
    const { container } = render(
      <VizBlock item={{ kind: 'hologram', spec: {}, title: '', source: '', at: 0 }} />
    )

    expect(container).toBeEmptyDOMElement()
  })
})

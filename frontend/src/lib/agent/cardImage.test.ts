import { afterEach, describe, expect, it, vi } from 'vitest'

const harness = vi.hoisted(() => ({ html2canvas: vi.fn() }))
vi.mock('html2canvas-pro', () => ({ default: harness.html2canvas }))

import {
  CAPTURE_IGNORE,
  CardSnapshots,
  canvasToPdf,
  captureCard,
  cardFileName,
  pdfFromJpeg,
} from './cardImage'

type CaptureOptions = {
  scale: number
  ignoreElements: (element: Element) => boolean
  onclone: (doc: Document) => void
}

function text(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => String.fromCharCode(byte)).join('')
}

/** jsdom's Blob has no `arrayBuffer`; its FileReader does read one. */
function bytesOf(blob: Blob): Promise<Uint8Array> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
    reader.onerror = () => reject(reader.error)
    reader.readAsArrayBuffer(blob)
  })
}

afterEach(() => {
  harness.html2canvas.mockReset()
  document.body.innerHTML = ''
})

describe('pdfFromJpeg', () => {
  const jpeg = Uint8Array.of(0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9)
  const pdf = text(pdfFromJpeg(jpeg, { width: 1600, height: 1000 }, { width: 600, height: 375 }))

  it('is one page the size asked, holding the image as it is', () => {
    expect(pdf.startsWith('%PDF-1.4\n')).toBe(true)
    expect(pdf).toContain('/MediaBox [0 0 600 375]')
    expect(pdf).toContain('q 600 0 0 375 0 0 cm /Im0 Do Q')
    expect(pdf).toContain('/Width 1600 /Height 1000')
    expect(pdf).toContain(
      `/Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n${text(jpeg)}\nendstream`
    )
    expect(pdf.endsWith('%%EOF\n')).toBe(true)
  })

  it('has a cross-reference table whose every offset lands on its object', () => {
    const startxref = Number(/startxref\n(\d+)\n%%EOF\n$/.exec(pdf)?.[1])
    expect(pdf.slice(startxref, startxref + 5)).toBe('xref\n')
    const entries = pdf.slice(startxref).split('\n').slice(2, 8)
    expect(entries.map((entry) => `${entry}\n`.length)).toEqual([20, 20, 20, 20, 20, 20])
    expect(entries[0]).toBe('0000000000 65535 f ')
    entries.slice(1).forEach((entry, index) => {
      const offset = Number(entry.slice(0, 10))
      expect(pdf.slice(offset, offset + 8)).toBe(`${index + 1} 0 obj\n`)
    })
    const draw = 'q 600 0 0 375 0 0 cm /Im0 Do Q'
    expect(pdf).toContain(`<< /Length ${draw.length} >>\nstream\n${draw}\nendstream`)
  })

  it('rounds the page to hundredths of a point', () => {
    const odd = text(pdfFromJpeg(jpeg, { width: 3, height: 3 }, { width: 100.12345, height: 7 }))
    expect(odd).toContain('/MediaBox [0 0 100.12 7]')
  })
})

describe('canvasToPdf', () => {
  it('sizes the page from the capture at 96 pixels to 72 points', async () => {
    const jpeg = '\xff\xd8\xff\xd9'
    const canvas = {
      width: 800,
      height: 400,
      toDataURL: vi.fn(() => `data:image/jpeg;base64,${btoa(jpeg)}`),
    } as unknown as HTMLCanvasElement

    const blob = canvasToPdf(canvas, 2)

    expect(blob.type).toBe('application/pdf')
    const pdf = text(await bytesOf(blob))
    expect(pdf).toContain('/MediaBox [0 0 300 150]')
    expect(pdf).toContain('/Width 800 /Height 400')
    expect(pdf).toContain(`stream\n${jpeg}\nendstream`)
  })
})

describe('cardFileName', () => {
  const when = new Date(2026, 11, 6, 9, 5, 7)

  it('is the title, made safe, and the moment', () => {
    expect(cardFileName('NIFTY 50 / 5m: Heikin Ashi!', when)).toBe(
      'openalgo-nifty-50-5m-heikin-ashi-2026-12-06-090507'
    )
  })

  it('falls back to card when nothing in the title is usable', () => {
    expect(cardFileName('???', when)).toBe('openalgo-card-2026-12-06-090507')
  })
})

describe('CardSnapshots', () => {
  it('lists the charts inside a card and forgets one that withdraws', async () => {
    const card = document.createElement('div')
    const inside = card.appendChild(document.createElement('div'))
    const outside = document.createElement('div')
    const snapshots = new CardSnapshots()
    const release = snapshots.register(inside, async () => 'a')
    snapshots.register(outside, async () => 'b')

    expect(snapshots.within(card).map(([host]) => host)).toEqual([inside])
    release()
    expect(snapshots.within(card)).toEqual([])
  })

  it('keeps a newer snapshot when an older one withdraws', () => {
    const host = document.createElement('div')
    const snapshots = new CardSnapshots()
    const older = snapshots.register(host, async () => 'old')
    const newer = async () => 'new'
    snapshots.register(host, newer)

    older()

    expect(snapshots.within(document.createElement('div'))).toEqual([])
    const card = document.createElement('div')
    card.appendChild(host)
    expect(snapshots.within(card)).toEqual([[host, newer]])
  })
})

describe('captureCard', () => {
  it("puts each chart's own picture in place of its live canvas", async () => {
    const card = document.body.appendChild(document.createElement('div'))
    const host = card.appendChild(document.createElement('div'))
    const live = host.appendChild(document.createElement('canvas'))
    const control = card.appendChild(document.createElement('div'))
    control.setAttribute(CAPTURE_IGNORE, '')
    const silent = card.appendChild(document.createElement('div'))
    const snapshots = new CardSnapshots()
    snapshots.register(host, async () => 'data:image/png;base64,CHART')
    snapshots.register(silent, async () => null)
    const result = {} as HTMLCanvasElement
    harness.html2canvas.mockResolvedValue(result)

    await expect(captureCard(card, snapshots)).resolves.toBe(result)

    const [target, options] = harness.html2canvas.mock.calls[0] as [HTMLElement, CaptureOptions]
    expect(target).toBe(card)
    expect(options.scale).toBe(2)
    expect(options.ignoreElements(live)).toBe(true)
    expect(options.ignoreElements(control)).toBe(true)
    expect(options.ignoreElements(card.appendChild(document.createElement('canvas')))).toBe(false)
    const elsewhere = document.body.appendChild(document.createElement('canvas'))
    expect(options.ignoreElements(elsewhere)).toBe(true)

    const copy = document.implementation.createHTMLDocument('copy')
    copy.body.innerHTML = '<div data-card-snapshot="0"><canvas></canvas><svg></svg></div>'
    options.onclone(copy)
    const swapped = copy.querySelector('[data-card-snapshot="0"]') as HTMLElement
    expect(swapped.children).toHaveLength(1)
    expect(swapped.querySelector('img')?.getAttribute('src')).toBe('data:image/png;base64,CHART')

    expect(host.hasAttribute('data-card-snapshot')).toBe(false)
  })

  it('draws a chart whose picture failed as it stands', async () => {
    const card = document.body.appendChild(document.createElement('div'))
    const host = card.appendChild(document.createElement('div'))
    const canvas = host.appendChild(document.createElement('canvas'))
    const snapshots = new CardSnapshots()
    snapshots.register(host, async () => {
      throw new Error('not drawn yet')
    })
    harness.html2canvas.mockResolvedValue({})

    await captureCard(card, snapshots)

    const [, options] = harness.html2canvas.mock.calls[0] as [HTMLElement, CaptureOptions]
    expect(options.ignoreElements(canvas)).toBe(false)
  })

  it('takes its marks off even when the capture fails', async () => {
    const card = document.body.appendChild(document.createElement('div'))
    const host = card.appendChild(document.createElement('div'))
    const snapshots = new CardSnapshots()
    snapshots.register(host, async () => 'data:image/png;base64,X')
    harness.html2canvas.mockRejectedValue(new Error('tainted'))

    await expect(captureCard(card, snapshots)).rejects.toThrow('tainted')
    expect(host.hasAttribute('data-card-snapshot')).toBe(false)
  })
})

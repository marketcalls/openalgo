/**
 * A card from the conversation, saved as a PNG or a one-page PDF.
 *
 * The card is drawn by `html2canvas-pro`, already the P&L tracker's screenshot
 * engine, loaded only when a save is asked for. A chart inside the card is not
 * copied from its live canvas: the chart registers a snapshot of itself and the
 * capture puts that image in its place. Two browser facts force this:
 *
 * - Chrome moves a canvas whose pixels are read back more than once to
 *   software rendering for the rest of the page's life, so copying a live chart
 *   on every save would slow that chart down. `html2canvas` copies the whole
 *   document, so the canvases of every other card are left out of the copy too.
 * - A WebGL canvas (a Plotly 3D surface) reads back blank unless it was created
 *   with `preserveDrawingBuffer`, which Plotly does not set.
 *
 * The PDF is written here rather than by a library: one page holding one JPEG
 * is a few hundred bytes of structure around the image.
 */
import { createContext, useContext } from 'react'

/** A chart's own picture of itself, as a data URL, or null when it has none yet. */
export type CardSnapshot = () => Promise<string | null>

/** The charts mounted inside one card, by host element. */
export class CardSnapshots {
  private readonly hosts = new Map<HTMLElement, CardSnapshot>()

  /**
   * Offer a snapshot for the chart drawn in `host`.
   *
   * @returns A function that withdraws it, for the chart's cleanup.
   */
  register(host: HTMLElement, snapshot: CardSnapshot): () => void {
    this.hosts.set(host, snapshot)
    return () => {
      if (this.hosts.get(host) === snapshot) this.hosts.delete(host)
    }
  }

  /** The registered charts inside `card`. */
  within(card: HTMLElement): Array<[HTMLElement, CardSnapshot]> {
    return [...this.hosts].filter(([host]) => card.contains(host))
  }
}

export const CardSnapshotContext = createContext<CardSnapshots | null>(null)

/** The card a chart is mounted in, or null outside one. */
export function useCardSnapshots(): CardSnapshots | null {
  return useContext(CardSnapshotContext)
}

/** Marks an element the capture leaves out, such as the save control itself. */
export const CAPTURE_IGNORE = 'data-card-capture-ignore'

const SNAPSHOT_MARK = 'data-card-snapshot'

/** Device pixels per CSS pixel in a capture: sharp on a high-density screen. */
export const CAPTURE_SCALE = 2

/**
 * Draw a card into a canvas.
 *
 * @param card - The element to capture.
 * @param snapshots - The charts registered inside it.
 * @returns A canvas at {@link CAPTURE_SCALE} times the card's size.
 */
export async function captureCard(
  card: HTMLElement,
  snapshots: CardSnapshots | null
): Promise<HTMLCanvasElement> {
  const entries = snapshots?.within(card) ?? []
  const images = await Promise.all(
    entries.map(async ([, snapshot]) => {
      try {
        return await snapshot()
      } catch {
        return null
      }
    })
  )
  const swaps = entries.flatMap(([host], index) => {
    const image = images[index]
    if (!image) return []
    const { width, height } = host.getBoundingClientRect()
    return [{ host, image, width, height }]
  })
  swaps.forEach(({ host }, index) => host.setAttribute(SNAPSHOT_MARK, String(index)))

  try {
    const { default: html2canvas } = await import('html2canvas-pro')
    return await html2canvas(card, {
      backgroundColor: getComputedStyle(document.body).backgroundColor || null,
      scale: CAPTURE_SCALE,
      logging: false,
      useCORS: true,
      ignoreElements: (element) =>
        element.hasAttribute(CAPTURE_IGNORE) ||
        (element instanceof HTMLCanvasElement &&
          (!card.contains(element) || swaps.some(({ host }) => host.contains(element)))),
      onclone: (cloned) => {
        swaps.forEach(({ image, width, height }, index) => {
          const target = cloned.querySelector(`[${SNAPSHOT_MARK}="${index}"]`)
          if (!target) return
          const picture = cloned.createElement('img')
          picture.src = image
          picture.alt = ''
          picture.style.cssText = `display:block;width:${width}px;height:${height}px`
          target.replaceChildren(picture)
        })
      },
    })
  } finally {
    for (const { host } of swaps) host.removeAttribute(SNAPSHOT_MARK)
  }
}

/** A canvas as PNG bytes. */
export function canvasToPng(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error('The card could not be encoded.'))),
      'image/png'
    )
  })
}

/** Points per CSS pixel: PDF measures in 1/72 inch, CSS in 1/96. */
const POINTS_PER_PIXEL = 72 / 96

/**
 * A canvas as a one-page PDF the size of the card.
 *
 * @param canvas - A capture from {@link captureCard}.
 * @param scale - Device pixels per CSS pixel in that capture.
 */
export function canvasToPdf(canvas: HTMLCanvasElement, scale = CAPTURE_SCALE): Blob {
  const dataUrl = canvas.toDataURL('image/jpeg', 0.92)
  const jpeg = Uint8Array.from(atob(dataUrl.slice(dataUrl.indexOf(',') + 1)), (char) =>
    char.charCodeAt(0)
  )
  const bytes = pdfFromJpeg(
    jpeg,
    { width: canvas.width, height: canvas.height },
    {
      width: (canvas.width / scale) * POINTS_PER_PIXEL,
      height: (canvas.height / scale) * POINTS_PER_PIXEL,
    }
  )
  return new Blob([bytes], { type: 'application/pdf' })
}

interface Size {
  width: number
  height: number
}

function points(value: number): string {
  return String(Math.round(value * 100) / 100)
}

/**
 * A PDF of one page, filled by one JPEG.
 *
 * @param jpeg - The image, embedded as it is (`/DCTDecode`).
 * @param pixels - The image's size in pixels.
 * @param page - The page's size in points.
 */
export function pdfFromJpeg(jpeg: Uint8Array, pixels: Size, page: Size): Uint8Array<ArrayBuffer> {
  const encoder = new TextEncoder()
  const chunks: Uint8Array[] = []
  const offsets: number[] = []
  let length = 0
  const push = (chunk: string | Uint8Array) => {
    const bytes = typeof chunk === 'string' ? encoder.encode(chunk) : chunk
    chunks.push(bytes)
    length += bytes.length
  }
  const object = (...body: Array<string | Uint8Array>) => {
    offsets.push(length)
    push(`${offsets.length} 0 obj\n`)
    for (const piece of body) push(piece)
    push('\nendobj\n')
  }

  const width = points(page.width)
  const height = points(page.height)
  const draw = `q ${width} 0 0 ${height} 0 0 cm /Im0 Do Q`

  push('%PDF-1.4\n')
  push(Uint8Array.of(0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a))
  object('<< /Type /Catalog /Pages 2 0 R >>')
  object('<< /Type /Pages /Kids [3 0 R] /Count 1 >>')
  object(
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${width} ${height}] ` +
      '/Resources << /XObject << /Im0 5 0 R >> >> /Contents 4 0 R >>'
  )
  object(`<< /Length ${draw.length} >>\nstream\n${draw}\nendstream`)
  object(
    `<< /Type /XObject /Subtype /Image /Width ${pixels.width} /Height ${pixels.height} ` +
      `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`,
    jpeg,
    '\nendstream'
  )

  const xref = length
  push(`xref\n0 ${offsets.length + 1}\n0000000000 65535 f \n`)
  for (const offset of offsets) push(`${String(offset).padStart(10, '0')} 00000 n \n`)
  push(`trailer\n<< /Size ${offsets.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`)

  const out = new Uint8Array(length)
  let at = 0
  for (const chunk of chunks) {
    out.set(chunk, at)
    at += chunk.length
  }
  return out
}

/**
 * A file name for a saved card: its title, made safe, and when it was saved.
 *
 * @param title - The card's title, or its kind when it has none.
 * @param now - The moment of the save.
 */
export function cardFileName(title: string, now: Date): string {
  const slug =
    title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60)
      .replace(/-+$/, '') || 'card'
  const pad = (value: number) => String(value).padStart(2, '0')
  const stamp =
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}-` +
    `${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return `openalgo-${slug}-${stamp}`
}

/** Hand a file to the browser's downloads. */
export function downloadBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

import type { Box } from '../measure/snapshot.ts'

/*
 * Functions that run inside the page through `page.evaluate` or
 * `addInitScript`. Playwright sends each one as source text, so none may use
 * anything from this module or its imports.
 */

declare global {
  interface Window {
    __designEvalMutations?: number
    __designEvalLooks?: Record<string, PageFocusLook>
  }
}

export interface PageFocusLook {
  outlineStyle: string
  outlineWidth: number
  outlineColor: string
  shadow: string
  borderColor: string
  bg: string
}

export interface FocusRead {
  /**
   * The marker its unfocused look was recorded under. Null when there is none,
   * and for a toast, which comes and goes on its own timer.
   */
  id: string | null
  tag: string
  sel: string
  owners?: string[]
  box: Box
  after: PageFocusLook
  backgrounds: string[]
}

/** Sets the stored theme before the app reads it, and counts DOM changes so the suite can tell when the page is still. */
export function prepareDocument(theme: string): void {
  localStorage.setItem(
    'openalgo-theme',
    JSON.stringify({ state: { mode: theme, color: 'zinc', appMode: 'live' }, version: 0 })
  )
  window.__designEvalMutations = 0
  new MutationObserver((records) => {
    window.__designEvalMutations = (window.__designEvalMutations ?? 0) + records.length
  }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true })
}

export function mutationCount(): number {
  return window.__designEvalMutations ?? 0
}

/** Where the page ended up, and the message when the app's error boundary replaced it. */
export function pageFacts(): { pathname: string; crash?: string } {
  const heading = [...document.querySelectorAll('h1')].find(
    (node) => node.textContent?.trim() === 'Something went wrong'
  )
  if (heading) {
    const message = (heading.nextElementSibling?.textContent ?? '').trim() || 'no message'
    return { pathname: location.pathname, crash: `page: ${message}` }
  }
  const section = [...document.querySelectorAll('[role=alert], [data-slot=alert]')].find((node) =>
    /could not be shown\. The error has been logged/.test(node.textContent ?? '')
  )
  if (section) {
    const text = (section.textContent ?? '').trim()
    return { pathname: location.pathname, crash: `section: ${text}` }
  }
  return { pathname: location.pathname }
}

/** Stops transitions and animations so a computed style is the final one, not a frame of a fade. */
export function freezeMotion(): void {
  const style = document.createElement('style')
  style.id = 'design-eval-freeze'
  style.textContent =
    '*, *::before, *::after { transition: none !important; animation-play-state: paused !important; caret-color: transparent !important; }'
  document.head.appendChild(style)
}

/** Records how every focusable element looks before it has focus, keyed by a marker attribute. */
export function recordFocusLooks(): number {
  const selector =
    'a[href], button, input, select, textarea, summary, [tabindex], [contenteditable="true"]'
  const looks: Record<string, PageFocusLook> = {}
  let index = 0
  for (const el of document.querySelectorAll<HTMLElement>(selector)) {
    const id = String(index++)
    el.setAttribute('data-design-eval-focus', id)
    const style = getComputedStyle(el)
    looks[id] = {
      outlineStyle: style.outlineStyle,
      outlineWidth: Number.parseFloat(style.outlineWidth) || 0,
      outlineColor: style.outlineColor,
      shadow: style.boxShadow,
      borderColor: style.borderTopColor,
      bg: style.backgroundColor,
    }
  }
  window.__designEvalLooks = looks
  return index
}

/** The element keyboard focus is on, how it looks now, and the backgrounds behind it from near to far. */
export function readFocus(): FocusRead | null {
  const el = document.activeElement as HTMLElement | null
  if (!el || el === document.body || el === document.documentElement) return null
  const style = getComputedStyle(el)
  const rect = el.getBoundingClientRect()
  const backgrounds: string[] = []
  for (let node = el.parentElement; node; node = node.parentElement) {
    const bg = getComputedStyle(node).backgroundColor
    backgrounds.push(bg)
    if (/^rgb\(/.test(bg) || /^(oklch|oklab|lab|lch)\([^/]*\)$/.test(bg)) break
  }
  const parts: string[] = []
  for (
    let node: Element | null = el, depth = 0;
    node && depth < 3;
    node = node.parentElement, depth++
  ) {
    const id = node.id && !/\d|_r_/.test(node.id) ? `#${node.id}` : ''
    const slot = node.getAttribute('data-slot')
    parts.unshift(`${node.tagName.toLowerCase()}${id}${slot ? `[data-slot=${slot}]` : ''}`)
  }
  return {
    id: el.closest('[data-sonner-toaster]') ? null : el.getAttribute('data-design-eval-focus'),
    tag: el.tagName.toLowerCase(),
    sel: parts.join(' > '),
    owners: (
      window as unknown as { __designEvalOwners?: (el: Element) => string[] }
    ).__designEvalOwners?.(el),
    box: {
      x: Math.round(rect.left + window.scrollX),
      y: Math.round(rect.top + window.scrollY),
      w: Math.round(rect.width),
      h: Math.round(rect.height),
    },
    after: {
      outlineStyle: style.outlineStyle,
      outlineWidth: Number.parseFloat(style.outlineWidth) || 0,
      outlineColor: style.outlineColor,
      shadow: style.boxShadow,
      borderColor: style.borderTopColor,
      bg: style.backgroundColor,
    },
    backgrounds,
  }
}

export function focusLookBefore(id: string): PageFocusLook | null {
  return window.__designEvalLooks?.[id] ?? null
}

/** Draws a labelled outline round each violation, in document coordinates. */
export function drawOutlines(marks: { box: Box; label: string }[]): void {
  const layer = document.createElement('div')
  layer.id = 'design-eval-outlines'
  layer.style.cssText =
    'position:absolute;left:0;top:0;width:0;height:0;pointer-events:none;z-index:2147483647'
  for (const { box, label } of marks) {
    const frame = document.createElement('div')
    frame.style.cssText = `position:absolute;left:${box.x}px;top:${box.y}px;width:${Math.max(box.w, 2)}px;height:${Math.max(box.h, 2)}px;outline:2px solid #e11d48;outline-offset:1px`
    const tag = document.createElement('span')
    tag.textContent = label
    tag.style.cssText =
      'position:absolute;left:0;top:-14px;font:10px/12px monospace;background:#e11d48;color:#fff;padding:0 2px;white-space:nowrap'
    frame.appendChild(tag)
    layer.appendChild(frame)
  }
  document.documentElement.appendChild(layer)
}

export function removeOutlines(): void {
  document.getElementById('design-eval-outlines')?.remove()
}

/** The share of pixels that differ between two PNGs given as data URLs, or 1 when their sizes differ. */
/**
 * Shrinks a screenshot to the mean colour of each `block` x `block` square, as
 * a PNG data URL. Font smoothing differs between Windows and Linux at the
 * edge of every glyph; averaged over a block it nearly cancels, while a moved,
 * resized or recoloured element still changes whole blocks.
 */
export async function shrinkImage(args: { src: string; block: number }): Promise<string> {
  const image = new Image()
  await new Promise<void>((resolve, reject) => {
    image.onload = () => resolve()
    image.onerror = () => reject(new Error('image did not decode'))
    image.src = args.src
  })
  const { naturalWidth: width, naturalHeight: height } = image
  const source = document.createElement('canvas')
  source.width = width
  source.height = height
  const context = source.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('no 2d canvas')
  context.drawImage(image, 0, 0)
  const pixels = context.getImageData(0, 0, width, height).data
  const columns = Math.ceil(width / args.block)
  const rows = Math.ceil(height / args.block)
  const target = document.createElement('canvas')
  target.width = columns
  target.height = rows
  const output = target.getContext('2d')
  if (!output) throw new Error('no 2d canvas')
  const small = output.createImageData(columns, rows)
  for (let row = 0; row < rows; row++) {
    for (let column = 0; column < columns; column++) {
      const sum = [0, 0, 0]
      let count = 0
      for (let y = row * args.block; y < Math.min(height, (row + 1) * args.block); y++) {
        for (let x = column * args.block; x < Math.min(width, (column + 1) * args.block); x++) {
          const at = (y * width + x) * 4
          sum[0] += pixels[at]
          sum[1] += pixels[at + 1]
          sum[2] += pixels[at + 2]
          count++
        }
      }
      const at = (row * columns + column) * 4
      small.data[at] = Math.round(sum[0] / count)
      small.data[at + 1] = Math.round(sum[1] / count)
      small.data[at + 2] = Math.round(sum[2] / count)
      small.data[at + 3] = 255
    }
  }
  output.putImageData(small, 0, 0)
  return target.toDataURL('image/png')
}

/** The share of pixels that differ by more than `channelTolerance` in any colour channel; 1 when the sizes differ. */
export async function diffImages(args: {
  a: string
  b: string
  channelTolerance: number
}): Promise<{
  ratio: number
  width: number
  height: number
  sameSize: boolean
}> {
  const load = (src: string) =>
    new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image()
      image.onload = () => resolve(image)
      image.onerror = () => reject(new Error('image did not decode'))
      image.src = src
    })
  const [first, second] = await Promise.all([load(args.a), load(args.b)])
  const width = first.naturalWidth
  const height = first.naturalHeight
  if (width !== second.naturalWidth || height !== second.naturalHeight) {
    return { ratio: 1, width, height, sameSize: false }
  }
  const pixels = (image: HTMLImageElement) => {
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d', { willReadFrequently: true })
    if (!context) throw new Error('no 2d canvas')
    context.drawImage(image, 0, 0)
    return context.getImageData(0, 0, width, height).data
  }
  const left = pixels(first)
  const right = pixels(second)
  let differ = 0
  for (let index = 0; index < left.length; index += 4) {
    if (
      Math.abs(left[index] - right[index]) > args.channelTolerance ||
      Math.abs(left[index + 1] - right[index + 1]) > args.channelTolerance ||
      Math.abs(left[index + 2] - right[index + 2]) > args.channelTolerance
    ) {
      differ++
    }
  }
  return { ratio: differ / (width * height), width, height, sameSize: true }
}

/** Adds the suite's stylesheet as soon as the document has a head. */
export function addStylesheet(css: string): void {
  const add = () => {
    const style = document.createElement('style')
    style.id = 'design-eval-fonts'
    style.textContent = css
    document.head.appendChild(style)
  }
  if (document.head) add()
  else document.addEventListener('DOMContentLoaded', add, { once: true })
}

/**
 * Installs `window.__designEvalOwners(element)`: the app components that
 * rendered an element, nearest first, read from the React fiber React 19
 * keeps on every DOM node under a `__reactFiber$` key; DOM a library built
 * outside React is charged to the nearest element React rendered. Only names the app
 * declares count, so library wrappers are skipped. With a page component
 * above it: up to two components, then the outermost page component, also
 * marked as `page`. Without one: the nearest component alone.
 */
export function installOwnerLookup(index: { names: string[]; pages: string[] }): void {
  const names = new Set(index.names)
  const pages = new Set(index.pages)
  type Fiber = { type?: unknown; return?: Fiber | null }
  const nameOf = (type: unknown): string | undefined => {
    const read = (value: unknown): string | undefined => {
      if (typeof value === 'function') {
        const fn = value as { displayName?: string; name?: string }
        return fn.displayName || fn.name
      }
      if (value && typeof value === 'object') {
        const wrapped = value as { displayName?: string; render?: unknown; type?: unknown }
        return wrapped.displayName || read(wrapped.render) || read(wrapped.type)
      }
      return undefined
    }
    return read(type)?.replace(/\$\d+$/, '')
  }
  const fiberOf = (el: Element): Fiber | undefined => {
    for (let node: Element | null = el; node; node = node.parentElement) {
      const key = Object.keys(node).find((name) => name.startsWith('__reactFiber$'))
      if (key) return (node as unknown as Record<string, Fiber | undefined>)[key]
    }
    return undefined
  }
  const owners = (el: Element): string[] => {
    let fiber = fiberOf(el)
    const chain: string[] = []
    let page = -1
    for (let depth = 0; fiber && depth < 600; depth += 1) {
      const name = nameOf(fiber.type)
      if (name && names.has(name) && chain[chain.length - 1] !== name) {
        chain.push(name)
        if (pages.has(name)) page = chain.length - 1
      }
      fiber = fiber.return ?? undefined
    }
    if (page < 0) return chain.slice(0, 1)
    const found: string[] & { page?: string } = [...chain.slice(0, Math.min(page, 2)), chain[page]]
    found.page = chain[page]
    return found
  }
  ;(window as unknown as { __designEvalOwners: typeof owners }).__designEvalOwners = owners
}

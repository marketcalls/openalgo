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
  id: string | null
  tag: string
  sel: string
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
    const id = node.id ? `#${node.id}` : ''
    const slot = node.getAttribute('data-slot')
    parts.unshift(`${node.tagName.toLowerCase()}${id}${slot ? `[data-slot=${slot}]` : ''}`)
  }
  return {
    id: el.getAttribute('data-design-eval-focus'),
    tag: el.tagName.toLowerCase(),
    sel: parts.join(' > '),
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

/**
 * One scheduler for every mascot on the page. A mascot registers a frame
 * function that draws and returns when it next wants to draw (`Infinity` to
 * sleep), and the clock runs only those that are due, on one animation frame,
 * skipping mascots that are off screen and all of them while the tab is hidden.
 */
export type Frame = (now: number) => number

export interface Ticket {
  /** Draw again at `at`, or on the next frame. */
  wake: (at?: number) => void
  dispose: () => void
}

interface Entry {
  frame: Frame
  due: number
  onScreen: boolean
}

const FRAME_MS = 1000 / 60
const SLACK_MS = 4

const entries = new Map<Element, Entry>()
let observer: IntersectionObserver | null = null
let frameRequest: number | null = null
let timer: ReturnType<typeof setTimeout> | null = null
let listening = false

function hidden(): boolean {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden'
}

function onVisibility(): void {
  if (!hidden()) schedule()
}

function observe(element: Element): void {
  if (typeof IntersectionObserver === 'undefined') return
  observer ??= new IntersectionObserver(
    (changes) => {
      for (const change of changes) {
        const entry = entries.get(change.target)
        if (entry) entry.onScreen = change.isIntersecting
      }
      schedule()
    },
    { rootMargin: '64px' }
  )
  observer.observe(element)
}

function cancel(): void {
  if (frameRequest != null) cancelAnimationFrame(frameRequest)
  if (timer != null) clearTimeout(timer)
  frameRequest = null
  timer = null
}

function schedule(): void {
  cancel()
  if (hidden()) return
  let next = Number.POSITIVE_INFINITY
  for (const entry of entries.values()) {
    if (entry.onScreen && entry.due < next) next = entry.due
  }
  if (!Number.isFinite(next)) return
  const wait = next - performance.now()
  if (wait <= FRAME_MS - SLACK_MS) {
    frameRequest = requestAnimationFrame(tick)
    return
  }
  timer = setTimeout(() => {
    timer = null
    frameRequest = requestAnimationFrame(tick)
  }, wait - 1)
}

function tick(now: number): void {
  frameRequest = null
  for (const entry of entries.values()) {
    if (entry.onScreen && entry.due <= now + SLACK_MS) entry.due = entry.frame(now)
  }
  schedule()
}

export function register(element: Element, frame: Frame): Ticket {
  const entry: Entry = { frame, due: Number.POSITIVE_INFINITY, onScreen: true }
  entries.set(element, entry)
  observe(element)
  if (!listening && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibility)
    listening = true
  }
  return {
    wake(at = performance.now()) {
      if (at < entry.due) {
        entry.due = at
        schedule()
      }
    },
    dispose() {
      entries.delete(element)
      observer?.unobserve(element)
      if (entries.size === 0) {
        cancel()
        observer?.disconnect()
        observer = null
        if (listening) document.removeEventListener('visibilitychange', onVisibility)
        listening = false
      }
    },
  }
}

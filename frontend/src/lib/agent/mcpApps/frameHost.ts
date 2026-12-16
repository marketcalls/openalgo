// Partly ported from OpenMausBot (src/components/app/app-frame-host.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: the frame loads OpenAlgo's fixed frame page and is sent the view's page to write, and a frame that leaves its page is closed.

import {
  APP_FRAME_LIMITS,
  type AppBridgeAdapter,
  type AppCall,
  type AppHostContext,
  createAppBridge,
} from './bridge'

/**
 * Exactly these two tokens: never allow-same-origin, allow-popups or
 * allow-top-navigation, and no `allow` attribute. Security invariant: without
 * allow-same-origin the view's origin is opaque, so it reads no OpenAlgo
 * cookie, storage or page, and its requests carry no cookie of OpenAlgo's.
 */
export const APP_FRAME_SANDBOX = 'allow-scripts allow-forms'

/** The fixed page each frame loads (`blueprints/agent_apps.py`), which writes the page it is sent. */
export const APP_FRAME_PATH = '/agent/api/apps/frame'

/** What the frame page says once it listens, and what it is sent back. */
export const FRAME_READY = 'openalgo-view-frame'
export const FRAME_PAGE = 'openalgo-view-page'

/** Loads of the frame element a view's own page causes: the frame page, then the page written over it. */
const PAGE_LOADS = 2

/** Focus that entered the frame within this long after a Tab press came from the keyboard. */
const TAB_ENTRY_MS = 1_000
/** How close to the frame the host last saw the pointer, for a frame in a process of its own (px). */
const NEAR_PX = 40

export interface AppEngagement {
  /** The trader is interacting with this frame now: focus entered it while the pointer was over it (or by Tab). */
  engaged(): boolean
  dispose(): void
}

/**
 * Focus moving into a frame is seen from outside as the window's `blur` with
 * the iframe as the active element; the pointer must be over it then, so a
 * frame cannot focus itself into being engaged. Chromium puts a sandboxed
 * frame in a process of its own and gives the page no pointer events once the
 * pointer is inside it, so the page keeps where it last saw the pointer.
 */
export function trackAppEngagement(iframe: HTMLIFrameElement): AppEngagement {
  const doc = iframe.ownerDocument
  const win = doc.defaultView
  let over = false
  let last: { x: number; y: number } | null = null
  let tabAt = Number.NEGATIVE_INFINITY
  let entered = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const near = () => {
    if (!last) return false
    const box = iframe.getBoundingClientRect()
    if (box.width <= 0 || box.height <= 0) return false
    return (
      last.x >= box.left - NEAR_PX &&
      last.x <= box.right + NEAR_PX &&
      last.y >= box.top - NEAR_PX &&
      last.y <= box.bottom + NEAR_PX
    )
  }
  const check = () => {
    timer = undefined
    if (doc.activeElement !== iframe || entered) return
    entered = over || near() || Date.now() - tabAt <= TAB_ENTRY_MS
  }
  const soon = () => {
    if (timer === undefined) timer = setTimeout(check, 0)
  }
  const onEnter = () => {
    over = true
  }
  const onLeave = () => {
    over = false
  }
  const onKey = (event: KeyboardEvent) => {
    if (event.key === 'Tab') tabAt = Date.now()
  }
  const onMove = (event: PointerEvent) => {
    last = { x: event.clientX, y: event.clientY }
  }
  const onGone = () => {
    last = null
  }
  const onLeft = () => {
    entered = false
  }
  iframe.addEventListener('pointerenter', onEnter)
  iframe.addEventListener('pointerleave', onLeave)
  iframe.addEventListener('focus', soon)
  iframe.addEventListener('blur', onLeft)
  doc.addEventListener('keydown', onKey, true)
  doc.addEventListener('pointermove', onMove, { capture: true, passive: true })
  doc.documentElement.addEventListener('mouseleave', onGone)
  win?.addEventListener('blur', soon)
  win?.addEventListener('focus', onLeft)
  return {
    engaged: () => {
      if (doc.activeElement !== iframe) entered = false
      return entered && doc.activeElement === iframe && doc.hasFocus()
    },
    dispose() {
      if (timer !== undefined) clearTimeout(timer)
      iframe.removeEventListener('pointerenter', onEnter)
      iframe.removeEventListener('pointerleave', onLeave)
      iframe.removeEventListener('focus', soon)
      iframe.removeEventListener('blur', onLeft)
      doc.removeEventListener('keydown', onKey, true)
      doc.removeEventListener('pointermove', onMove, { capture: true })
      doc.documentElement.removeEventListener('mouseleave', onGone)
      win?.removeEventListener('blur', soon)
      win?.removeEventListener('focus', onLeft)
    },
  }
}

export type AppFrameAdapter = Omit<AppBridgeAdapter, 'post' | 'engaged' | 'now'>

export interface AppFrameHostOptions {
  container: HTMLElement
  call: AppCall
  /** The page to write, its policy already first (`viewDocument`). */
  document: string
  /** Where the frame page is served: OpenAlgo's own origin, or the API's. */
  frameUrl: string
  title: string
  height: number
  hostContext: AppHostContext
  hostVersion: string
  adapter: AppFrameAdapter
  /** The view loaded a page other than its own: the frame is closed. */
  onLeft(): void
  log?(params: unknown): void
}

export interface AppFrameHost {
  readonly iframe: HTMLIFrameElement
  contextChanged(partial: AppHostContext): void
  /** The frame is fitted to its container instead of to the size the view reports. */
  fill(on: boolean): void
  /** ui/resource-teardown, then the frame goes, whatever the view answered. */
  retire(): void
  destroy(): void
}

const PARKED_ID = 'openalgo-view-frames-leaving'

function parkingPlace(doc: Document): HTMLElement {
  const existing = doc.getElementById(PARKED_ID)
  if (existing) return existing
  const place = doc.createElement('div')
  place.id = PARKED_ID
  place.setAttribute('aria-hidden', 'true')
  place.setAttribute('inert', '')
  Object.assign(place.style, {
    position: 'fixed',
    left: '-100000px',
    top: '0',
    width: '0',
    height: '0',
    overflow: 'hidden',
    pointerEvents: 'none',
  })
  doc.body.appendChild(place)
  return place
}

type MovableParent = HTMLElement & { moveBefore?: (node: Node, child: Node | null) => void }

export function createAppIframe(
  doc: Document,
  title: string,
  height: number,
  theme?: 'light' | 'dark'
): HTMLIFrameElement {
  // react-doctor-disable-next-line react-doctor/iframe-missing-sandbox -- the DOM's createElement, not React's: the sandbox is set on the next line, before the frame has a src or a parent
  const iframe = doc.createElement('iframe')
  iframe.setAttribute('sandbox', APP_FRAME_SANDBOX)
  iframe.setAttribute('referrerpolicy', 'no-referrer')
  iframe.setAttribute('title', title)
  iframe.setAttribute('data-mcp-app-frame', '')
  const style = iframe.style
  style.display = 'block'
  style.width = '100%'
  style.height = `${Math.max(APP_FRAME_LIMITS.minHeight, Math.round(height))}px`
  style.border = '0'
  style.background = 'transparent'
  if (theme) style.colorScheme = theme
  return iframe
}

/** Whether a message is the frame page saying it listens. */
function isFrameReady(data: unknown): boolean {
  return (
    typeof data === 'object' && data !== null && (data as { type?: unknown }).type === FRAME_READY
  )
}

export function mountAppFrame(options: AppFrameHostOptions): AppFrameHost {
  const { container } = options
  const ownerDocument = container.ownerDocument
  const win = ownerDocument.defaultView
  const iframe = createAppIframe(
    ownerDocument,
    options.title,
    options.height,
    options.hostContext.theme
  )
  const engagement = trackAppEngagement(iframe)
  let gone = false
  let leaving = false
  let written = false
  let filled = false
  let reported = options.height
  let loads = 0
  const bridge = createAppBridge({
    call: options.call,
    hostContext: options.hostContext,
    hostVersion: options.hostVersion,
    source: () => iframe.contentWindow,
    ...(options.log ? { log: options.log } : {}),
    adapter: {
      ...options.adapter,
      post: (message) => iframe.contentWindow?.postMessage(message, '*'),
      resize: (height) => {
        reported = height
        if (!filled) iframe.style.height = `${height}px`
        if (!leaving) options.adapter.resize(height)
      },
      engaged: () => !leaving && engagement.engaged(),
      now: () => Date.now(),
    },
  })
  const onMessage = (event: MessageEvent) => {
    if (event.source !== iframe.contentWindow) return
    if (!written && isFrameReady(event.data)) {
      written = true
      iframe.contentWindow?.postMessage({ type: FRAME_PAGE, html: options.document }, '*')
      return
    }
    bridge.handleMessage({ source: event.source, data: event.data })
  }
  const destroy = () => {
    if (gone) return
    gone = true
    win?.removeEventListener('message', onMessage)
    iframe.removeEventListener('load', onLoad)
    bridge.dispose()
    engagement.dispose()
    iframe.remove()
  }
  function onLoad() {
    loads += 1
    if (loads <= PAGE_LOADS || leaving || gone) return
    destroy()
    options.onLeft()
  }
  win?.addEventListener('message', onMessage)
  iframe.addEventListener('load', onLoad)
  iframe.src = options.frameUrl
  container.appendChild(iframe)

  return {
    iframe,
    contextChanged: (partial) => {
      if (gone) return
      if (partial.theme) iframe.style.colorScheme = partial.theme
      bridge.contextChanged(partial)
    },
    fill(on) {
      if (gone) return
      filled = on
      iframe.style.height = on ? '100%' : `${reported}px`
    },
    retire() {
      if (gone || leaving) return
      leaving = true
      const movable = typeof (ownerDocument.body as MovableParent | null)?.moveBefore === 'function'
      const place =
        movable && bridge.initialized && iframe.isConnected
          ? (parkingPlace(ownerDocument) as MovableParent)
          : null
      if (!place?.moveBefore) {
        void bridge.teardown()
        destroy()
        return
      }
      try {
        iframe.style.width = `${Math.round(iframe.getBoundingClientRect().width) || 0}px`
        place.moveBefore(iframe, null)
      } catch {
        void bridge.teardown()
        destroy()
        return
      }
      void bridge.teardown().finally(destroy)
    },
    destroy,
  }
}

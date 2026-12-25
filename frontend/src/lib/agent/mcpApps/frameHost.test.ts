/**
 * The frame a connector's view runs in: sandboxed with an opaque origin, sent
 * its page once by its own frame page, and closed when it leaves that page.
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AppCall } from './bridge'
import {
  APP_FRAME_PATH,
  APP_FRAME_SANDBOX,
  createAppIframe,
  FRAME_PAGE,
  FRAME_READY,
  mountAppFrame,
} from './frameHost'

const CALL: AppCall = {
  tool: { name: 'create_view' },
  input: {},
  result: { content: [] },
  network: { connect: [], resources: [] },
}

function mount() {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const onLeft = vi.fn()
  const resize = vi.fn()
  const host = mountAppFrame({
    container,
    call: CALL,
    document: '<p>view</p>',
    frameUrl: APP_FRAME_PATH,
    title: 'Draw Diagram',
    height: 200,
    hostContext: { theme: 'light' },
    hostVersion: '1',
    adapter: {
      callRpc: vi.fn(),
      sendMessage: vi.fn(),
      openLink: vi.fn(),
      requestDisplayMode: (mode) => mode,
      resize,
      teardownRequested: vi.fn(),
    },
    onLeft,
  })
  const frame = host.iframe.contentWindow as Window
  const posted = vi.spyOn(frame, 'postMessage').mockImplementation(() => undefined)
  const fromFrame = (data: unknown, source: unknown = frame) =>
    window.dispatchEvent(new MessageEvent('message', { data, source: source as Window }))
  return { container, host, onLeft, posted, fromFrame, resize }
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('the frame element', () => {
  it('is sandboxed to scripts and forms only, with no referrer and no permissions', () => {
    const iframe = createAppIframe(document, 'Draw', 10, 'dark')
    expect(iframe.getAttribute('sandbox')).toBe(APP_FRAME_SANDBOX)
    expect(APP_FRAME_SANDBOX.split(' ').sort()).toEqual(['allow-forms', 'allow-scripts'])
    expect(iframe.hasAttribute('allow')).toBe(false)
    expect(iframe.hasAttribute('srcdoc')).toBe(false)
    expect(iframe.getAttribute('referrerpolicy')).toBe('no-referrer')
    expect(iframe.style.height).toBe('80px')
    expect(iframe.style.colorScheme).toBe('dark')
  })

  it("loads OpenAlgo's fixed frame page, never the view's page as a page", () => {
    const { host } = mount()
    expect(host.iframe.getAttribute('src')).toBe(APP_FRAME_PATH)
    expect(host.iframe.getAttribute('sandbox')).toBe(APP_FRAME_SANDBOX)
  })
})

describe("sending the view's page", () => {
  it('sends it once, when its own frame says it listens', () => {
    const { fromFrame, posted } = mount()
    fromFrame({ type: FRAME_READY })
    fromFrame({ type: FRAME_READY })
    expect(posted.mock.calls.filter(([message]) => message?.type === FRAME_PAGE)).toEqual([
      [{ type: FRAME_PAGE, html: '<p>view</p>' }, '*'],
    ])
  })

  it('ignores the same words from any other window', () => {
    const { fromFrame, posted } = mount()
    fromFrame({ type: FRAME_READY }, window)
    fromFrame({ type: FRAME_READY }, null)
    expect(posted).not.toHaveBeenCalled()
  })
})

describe('a view that leaves its page', () => {
  it('keeps the frame through the frame page and the written page, and closes it on the next', () => {
    const { container, host, onLeft } = mount()
    host.iframe.dispatchEvent(new Event('load'))
    host.iframe.dispatchEvent(new Event('load'))
    expect(onLeft).not.toHaveBeenCalled()
    expect(container.contains(host.iframe)).toBe(true)
    host.iframe.dispatchEvent(new Event('load'))
    expect(onLeft).toHaveBeenCalledOnce()
    expect(container.contains(host.iframe)).toBe(false)
  })
})

describe('the size', () => {
  it('fills its box full screen and goes back to the size the view reported', () => {
    const { host } = mount()
    host.fill(true)
    expect(host.iframe.style.height).toBe('100%')
    host.fill(false)
    expect(host.iframe.style.height).toBe('200px')
  })

  it('goes quiet once destroyed', () => {
    const { host, fromFrame, posted } = mount()
    host.destroy()
    fromFrame({ type: FRAME_READY })
    host.contextChanged({ theme: 'dark' })
    expect(posted).not.toHaveBeenCalled()
  })
})

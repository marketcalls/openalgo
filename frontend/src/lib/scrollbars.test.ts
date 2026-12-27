import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MOUSE_CHECK_MS, SCROLLBAR_HIDE_MS, showScrollbarsInUse } from './scrollbars'

let stop: () => void
let list: HTMLElement
let row: HTMLElement

/** jsdom lays nothing out: a 200 by 100 box with a 10px bar at the right and a long content. */
function layOut(element: HTMLElement, sizes: Record<string, number>) {
  for (const [name, value] of Object.entries(sizes)) {
    Object.defineProperty(element, name, { value, configurable: true })
  }
}

function movePointer(x: number, pointerType = 'mouse') {
  const event = new MouseEvent('pointermove', { bubbles: true, clientX: x, clientY: 50 })
  Object.defineProperty(event, 'pointerType', { value: pointerType })
  list.dispatchEvent(event)
}

const shown = (element: Element) => element.hasAttribute('data-scrolling')

beforeEach(() => {
  vi.useFakeTimers()
  list = document.createElement('div')
  row = document.createElement('div')
  list.append(row)
  document.body.append(list)
  layOut(list, { clientWidth: 190, clientHeight: 100, scrollWidth: 190, scrollHeight: 900 })
  list.getBoundingClientRect = () => new DOMRect(0, 0, 200, 100)
  stop = showScrollbarsInUse()
})

afterEach(() => {
  stop()
  list.remove()
  vi.useRealTimers()
})

describe('showScrollbarsInUse', () => {
  it('shows only the bar of the element that scrolls, then hides it', () => {
    expect(shown(list)).toBe(false)

    list.dispatchEvent(new Event('scroll'))
    expect(shown(list)).toBe(true)
    expect(shown(row)).toBe(false)
    expect(shown(document.documentElement)).toBe(false)

    vi.advanceTimersByTime(SCROLLBAR_HIDE_MS)
    expect(shown(list)).toBe(false)
  })

  it('keeps the bar until the last scroll is over', () => {
    list.dispatchEvent(new Event('scroll'))
    vi.advanceTimersByTime(SCROLLBAR_HIDE_MS - 1)
    list.dispatchEvent(new Event('scroll'))
    vi.advanceTimersByTime(SCROLLBAR_HIDE_MS - 1)
    expect(shown(list)).toBe(true)
    vi.advanceTimersByTime(1)
    expect(shown(list)).toBe(false)
  })

  it("shows the page's own bar when the document scrolls", () => {
    document.dispatchEvent(new Event('scroll'))
    expect(shown(document.documentElement)).toBe(true)
  })

  it('shows the bar as long as the mouse is on it, and not over the content', () => {
    movePointer(100)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    expect(shown(list)).toBe(false)

    movePointer(195)
    vi.advanceTimersByTime(SCROLLBAR_HIDE_MS * 5)
    expect(shown(list)).toBe(true)

    movePointer(100)
    vi.advanceTimersByTime(MOUSE_CHECK_MS + SCROLLBAR_HIDE_MS)
    expect(shown(list)).toBe(false)
  })

  it('sees a mouse that is flicked to the bar and stops there', () => {
    movePointer(100)
    vi.advanceTimersByTime(1)
    movePointer(195)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    expect(shown(list)).toBe(true)
  })

  it('shows nothing when the list has scrolled away from under the mouse', () => {
    movePointer(195)
    list.getBoundingClientRect = () => new DOMRect(0, -400, 200, 100)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    expect(shown(list)).toBe(false)
  })

  it('hides the bar when the mouse leaves the window from it', () => {
    movePointer(195)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    document.documentElement.dispatchEvent(new Event('pointerleave'))
    vi.advanceTimersByTime(SCROLLBAR_HIDE_MS)
    expect(shown(list)).toBe(false)
  })

  it('shows nothing at the edge of an element that has nothing to scroll', () => {
    layOut(list, { scrollHeight: 100 })
    movePointer(195)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    expect(shown(list)).toBe(false)
  })

  it('leaves a finger at the edge alone', () => {
    movePointer(195, 'touch')
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    expect(shown(list)).toBe(false)
  })

  it('leaves no mark and no listener behind when stopped', () => {
    list.dispatchEvent(new Event('scroll'))
    movePointer(195)
    vi.advanceTimersByTime(MOUSE_CHECK_MS)
    stop()
    expect(shown(list)).toBe(false)
    list.dispatchEvent(new Event('scroll'))
    expect(shown(list)).toBe(false)
  })
})

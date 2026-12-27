import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SCROLLBAR_HIDE_MS, showScrollbarsInUse } from './scrollbars'

let stop: () => void
let list: HTMLElement
let row: HTMLElement

/** jsdom lays nothing out: a 200 by 100 box with a 10px bar at the right and a long content. */
function layOut(element: HTMLElement, sizes: Record<string, number>) {
  for (const [name, value] of Object.entries(sizes)) {
    Object.defineProperty(element, name, { value, configurable: true })
  }
}

function moveMouse(x: number, at: number, init: { pointerType?: string } = {}) {
  const event = new MouseEvent('pointermove', { bubbles: true })
  Object.defineProperties(event, {
    pointerType: { value: init.pointerType ?? 'mouse' },
    offsetX: { value: x },
    offsetY: { value: 50 },
    timeStamp: { value: at },
  })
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

  it('shows the bar while the mouse is on it, and not over the content', () => {
    moveMouse(100, 1000)
    expect(shown(list)).toBe(false)
    moveMouse(195, 2000)
    expect(shown(list)).toBe(true)
  })

  it('shows nothing at the edge of an element that has nothing to scroll', () => {
    layOut(list, { scrollHeight: 100 })
    moveMouse(195, 1000)
    expect(shown(list)).toBe(false)
  })

  it('leaves a finger at the edge alone', () => {
    moveMouse(195, 1000, { pointerType: 'touch' })
    expect(shown(list)).toBe(false)
  })

  it('leaves no mark and no listener behind when stopped', () => {
    list.dispatchEvent(new Event('scroll'))
    stop()
    expect(shown(list)).toBe(false)
    list.dispatchEvent(new Event('scroll'))
    expect(shown(list)).toBe(false)
  })
})

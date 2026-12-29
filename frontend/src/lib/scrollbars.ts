/** How long a scrollbar stays after the last scroll, or after the mouse leaves it. */
export const SCROLLBAR_HIDE_MS = 800

/** Reading an element's size can force a layout, so the mouse is looked up this often at most. */
export const MOUSE_CHECK_MS = 100

/** `index.css` draws the scrollbar of an element that carries this attribute and hides the rest. */
const IN_USE = 'data-scrolling'

function boxOf(element: Element) {
  // The page's own bar is at the edge of the window, wherever the page has scrolled to.
  return element === document.documentElement
    ? { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight }
    : element.getBoundingClientRect()
}

function isOnScrollbar({ clientX, clientY }: MouseEvent, element: Element): boolean {
  const { left, top, right, bottom } = boxOf(element)
  if (clientX < left || clientX >= right || clientY < top || clientY >= bottom) return false
  const { clientLeft, clientTop, clientWidth, clientHeight, scrollWidth, scrollHeight } = element
  return (
    (clientX >= left + clientLeft + clientWidth && scrollHeight > clientHeight) ||
    (clientY >= top + clientTop + clientHeight && scrollWidth > clientWidth)
  )
}

/**
 * Show each scrollbar only while it is in use: while its element scrolls, and
 * while the mouse is on the bar, so that it can still be found and dragged.
 *
 * @returns A function that stops watching.
 */
export function showScrollbarsInUse(): () => void {
  const hiding = new Map<Element, ReturnType<typeof setTimeout>>()
  let underMouse: Element | null = null
  let lastMove: PointerEvent | undefined
  let nextCheck: ReturnType<typeof setTimeout> | undefined

  const hide = (element: Element) => {
    hiding.delete(element)
    element.removeAttribute(IN_USE)
  }
  const show = (element: Element) => {
    clearTimeout(hiding.get(element))
    hiding.delete(element)
    if (!element.hasAttribute(IN_USE)) element.setAttribute(IN_USE, '')
    if (element === underMouse) return
    hiding.set(
      element,
      setTimeout(() => hide(element), SCROLLBAR_HIDE_MS)
    )
  }
  const setUnderMouse = (element: Element | null) => {
    if (element === underMouse) return
    const left = underMouse
    underMouse = element
    if (left) show(left)
    if (element) show(element)
  }

  const checkMouse = () => {
    nextCheck = undefined
    const target = lastMove?.target
    const onBar = lastMove && target instanceof Element && isOnScrollbar(lastMove, target)
    setUnderMouse(onBar ? target : null)
  }
  const onPointer = (event: PointerEvent) => {
    if (event.pointerType !== 'mouse') return
    lastMove = event
    nextCheck ??= setTimeout(checkMouse, MOUSE_CHECK_MS)
  }
  const onPointerLeave = () => {
    clearTimeout(nextCheck)
    nextCheck = undefined
    setUnderMouse(null)
  }
  const onScroll = ({ target }: Event) => {
    if (target === document) show(document.documentElement)
    else if (target instanceof Element) show(target)
  }

  const page = document.documentElement
  // A scroll does not bubble, but it can be captured on its way down.
  const passively = { capture: true, passive: true }
  document.addEventListener('scroll', onScroll, passively)
  document.addEventListener('pointermove', onPointer, passively)
  // Inside a frame the mouse reports nothing here but that it went over the frame.
  document.addEventListener('pointerover', onPointer, passively)
  page.addEventListener('pointerleave', onPointerLeave)
  return () => {
    document.removeEventListener('scroll', onScroll, passively)
    document.removeEventListener('pointermove', onPointer, passively)
    document.removeEventListener('pointerover', onPointer, passively)
    page.removeEventListener('pointerleave', onPointerLeave)
    onPointerLeave()
    for (const [element, timer] of [...hiding]) {
      clearTimeout(timer)
      hide(element)
    }
  }
}

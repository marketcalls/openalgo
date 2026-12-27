/** How long a scrollbar stays after the last scroll, or after the pointer leaves it. */
export const SCROLLBAR_HIDE_MS = 800

/** Reading an element's size can force a layout, so the pointer is looked at this often at most. */
const POINTER_CHECK_MS = 100

/** `index.css` draws the scrollbar of an element that carries this attribute and hides the rest. */
const IN_USE = 'data-scrolling'

function isOnScrollbar({ offsetX, offsetY }: MouseEvent, element: Element): boolean {
  const { clientWidth, clientHeight, scrollWidth, scrollHeight } = element
  return (
    (offsetX >= clientWidth && scrollHeight > clientHeight) ||
    (offsetY >= clientHeight && scrollWidth > clientWidth)
  )
}

/**
 * Show each scrollbar only while it is in use: while its element scrolls, and
 * while a mouse is on the bar, so that it can still be found and dragged.
 *
 * @returns A function that stops watching.
 */
export function showScrollbarsInUse(): () => void {
  const hiding = new Map<Element, ReturnType<typeof setTimeout>>()
  let checkedAt = Number.NEGATIVE_INFINITY

  const hide = (element: Element) => {
    hiding.delete(element)
    element.removeAttribute(IN_USE)
  }
  const show = (element: Element) => {
    const timer = hiding.get(element)
    if (timer === undefined) element.setAttribute(IN_USE, '')
    else clearTimeout(timer)
    hiding.set(
      element,
      setTimeout(() => hide(element), SCROLLBAR_HIDE_MS)
    )
  }

  const onScroll = ({ target }: Event) => {
    if (target === document) show(document.documentElement)
    else if (target instanceof Element) show(target)
  }
  const onPointerMove = (event: PointerEvent) => {
    if (event.pointerType !== 'mouse' || event.timeStamp - checkedAt < POINTER_CHECK_MS) return
    checkedAt = event.timeStamp
    if (event.target instanceof Element && isOnScrollbar(event, event.target)) show(event.target)
  }

  // A scroll does not bubble, but it can be captured on its way down.
  const passively = { capture: true, passive: true }
  document.addEventListener('scroll', onScroll, passively)
  document.addEventListener('pointermove', onPointerMove, passively)
  return () => {
    document.removeEventListener('scroll', onScroll, passively)
    document.removeEventListener('pointermove', onPointerMove, passively)
    for (const [element, timer] of [...hiding]) {
      clearTimeout(timer)
      hide(element)
    }
  }
}

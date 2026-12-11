/**
 * Keeps every URL inside a view from leaving the browser.
 *
 * Security invariant: the Intelligent UI library's markdown draws
 * `[label](https://...)` as a link (@openuidev/intelligent-ui-library 0.0.6,
 * markdownBlocks), and a link can be built from Query data or an @function the
 * server's URL check never sees. So no element a view draws keeps an
 * attribute that names a URL, and a click on a link inside it goes nowhere.
 * That covers the panels the library portals into `document.body` (Popover,
 * Celebration), which carry react-components' `openui-theme-portal-<id>`
 * class. OpenAlgo's own market cards, marked `data-view-market`, are left alone.
 */

const URL_ATTRIBUTES = new Set([
  'href',
  'src',
  'srcset',
  'action',
  'formaction',
  'poster',
  'background',
  'ping',
  'data',
])

const TRUSTED = '[data-view-market]'
const PORTAL_CLASS = 'openui-theme-portal-'

function disarmElement(element: Element): void {
  if (element.closest(TRUSTED)) return
  for (const attribute of [...element.attributes]) {
    if (URL_ATTRIBUTES.has(attribute.localName)) element.removeAttributeNode(attribute)
  }
}

function disarmTree(root: Element): void {
  disarmElement(root)
  for (const element of root.querySelectorAll('*')) disarmElement(element)
}

function refuseLink(root: Element, event: Event): void {
  const target = event.target
  if (!(target instanceof Element)) return
  const link = target.closest('a, area')
  if (link && root.contains(link) && !link.closest(TRUSTED)) event.preventDefault()
}

function guardTree(root: Element): () => void {
  disarmTree(root)
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === 'attributes' && record.target instanceof Element) {
        disarmElement(record.target)
      }
      for (const node of record.addedNodes) if (node instanceof Element) disarmTree(node)
    }
  })
  observer.observe(root, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: [...URL_ATTRIBUTES],
  })
  const refuse = (event: Event) => refuseLink(root, event)
  root.addEventListener('click', refuse, true)
  root.addEventListener('auxclick', refuse, true)
  return () => {
    observer.disconnect()
    root.removeEventListener('click', refuse, true)
    root.removeEventListener('auxclick', refuse, true)
  }
}

function isPortal(node: Node): node is Element {
  return (
    node instanceof Element && [...node.classList].some((name) => name.startsWith(PORTAL_CLASS))
  )
}

function guardPortals(): () => void {
  const guarded = new Map<Node, () => void>()
  const add = (node: Node) => {
    if (isPortal(node) && !guarded.has(node)) guarded.set(node, guardTree(node))
  }
  const remove = (node: Node) => {
    guarded.get(node)?.()
    guarded.delete(node)
  }
  for (const child of document.body.children) add(child)
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      for (const node of record.removedNodes) remove(node)
      for (const node of record.addedNodes) add(node)
    }
  })
  observer.observe(document.body, { childList: true })
  return () => {
    observer.disconnect()
    for (const node of [...guarded.keys()]) remove(node)
  }
}

let viewsGuarded = 0
let stopPortals: (() => void) | undefined

/**
 * Strip URL attributes from everything in `root` and in the library's
 * portalled panels, now and as they change.
 *
 * @returns A function that stops guarding.
 */
export function guardView(root: HTMLElement): () => void {
  const stopView = guardTree(root)
  viewsGuarded += 1
  if (viewsGuarded === 1) stopPortals = guardPortals()
  return () => {
    stopView()
    viewsGuarded -= 1
    if (viewsGuarded === 0) {
      stopPortals?.()
      stopPortals = undefined
    }
  }
}

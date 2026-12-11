/**
 * Keeps every URL inside a view from leaving the browser.
 *
 * Security invariant: the Intelligent UI library's markdown draws
 * `[label](https://...)` as a link (@openuidev/intelligent-ui-library 0.0.6,
 * markdownBlocks), and a link can be built from Query data or an @function the
 * server's URL check never sees. So no element a view draws keeps an
 * attribute that names a URL, and a click on a link inside it goes nowhere.
 * OpenAlgo's own market cards, marked `data-view-market`, are left alone.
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

/**
 * Strip URL attributes from everything in `root`, now and as it changes.
 *
 * @returns A function that stops guarding.
 */
export function guardView(root: HTMLElement): () => void {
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

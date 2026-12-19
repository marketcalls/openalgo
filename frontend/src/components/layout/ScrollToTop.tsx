import { useEffectEvent, useLayoutEffect } from 'react'
import { useLocation, useNavigationType } from 'react-router'

/**
 * Opens each new page at its top. The router leaves the window where it was,
 * so a link followed from far down one page would open the next one part way
 * down. Back and forward are left to the browser, which returns the reader to
 * where they were; a link to an anchor scrolls to the anchor instead; and a
 * change to the query alone (a tab, a filter) keeps the reader's place.
 */
export function ScrollToTop() {
  const { pathname, hash } = useLocation()
  const navigationType = useNavigationType()

  // An effect event, so the kind of navigation is read without becoming a
  // dependency: it turns from POP to PUSH on the first link followed, and as a
  // dependency it would scroll a page whose query alone changed.
  const openAtTop = useEffectEvent((toAnchor: boolean) => {
    if (navigationType === 'POP' || toAnchor) return
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
  })

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new path is what calls for the scroll, though the effect does not read it
  useLayoutEffect(() => {
    openAtTop(hash !== '')
  }, [pathname, hash])

  return null
}

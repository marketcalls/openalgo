import { useEffect } from 'react'

/** The keys that focus the agent sidebar's search, as its tooltip names them; Cmd+K on a Mac. */
export const SEARCH_KEYS = 'Ctrl+K'

/** The same keys in `aria-keyshortcuts` form. */
export const SEARCH_ARIA_KEYS = 'Control+K Meta+K'

type ShortcutKey = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>

/** Ctrl+K or Cmd+K, never with Shift: Ctrl+Shift+K belongs to the chat's message box. */
export function isSearchShortcut(event: ShortcutKey): boolean {
  return (
    (event.ctrlKey || event.metaKey) &&
    !event.shiftKey &&
    !event.altKey &&
    event.key.toLowerCase() === 'k'
  )
}

/** Calls `onSearch` for Ctrl+K anywhere on the page, unless something nearer took the key first. */
export function useSearchShortcut(onSearch: () => void): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !isSearchShortcut(event)) return
      event.preventDefault()
      onSearch()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onSearch])
}

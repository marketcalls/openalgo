/**
 * What a view's components need from the chat and from the view around them.
 */

import { createContext, useContext, useSyncExternalStore } from 'react'
import { SourceBook, ViewVisibility } from './viewData'

/** The chat views are drawn in. */
export interface ViewHost {
  /** Null until the chat is saved. */
  conversationId: number | null
  /**
   * Sends the trader's message in this chat, as a connector's view asks
   * (`ui/message`). False when another view message is still waiting to go.
   */
  sendMessage?: (text: string) => boolean
}

export const ViewHostContext = createContext<ViewHost>({ conversationId: null })

/** The chat views are drawn in. */
export function useViewHost(): ViewHost {
  return useContext(ViewHostContext)
}

/** One view: its chat, where its Sources line is collected, and whether it is on screen. */
export interface ViewScope {
  conversationId: number | null
  sources: SourceBook
  visibility?: ViewVisibility
}

const FALLBACK: ViewScope = { conversationId: null, sources: new SourceBook() }
const ALWAYS_SHOWN = new ViewVisibility()

export const ViewScopeContext = createContext<ViewScope>(FALLBACK)

/** The view a component is drawn in. */
export function useViewScope(): ViewScope {
  return useContext(ViewScopeContext)
}

/** Whether the view this component is drawn in is on screen. */
export function useViewShown(): boolean {
  const visibility = useViewScope().visibility ?? ALWAYS_SHOWN
  return useSyncExternalStore(visibility.subscribe, visibility.snapshot, visibility.snapshot)
}

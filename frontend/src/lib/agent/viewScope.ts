/**
 * What a view's components need from the chat and from the view around them.
 */

import { createContext, useContext } from 'react'
import { SourceBook } from './viewData'

/** The chat views are drawn in. */
export interface ViewHost {
  /** Null until the chat is saved. */
  conversationId: number | null
}

export const ViewHostContext = createContext<ViewHost>({ conversationId: null })

/** The chat views are drawn in. */
export function useViewHost(): ViewHost {
  return useContext(ViewHostContext)
}

/** One view: its chat, and where its Sources line is collected. */
export interface ViewScope {
  conversationId: number | null
  sources: SourceBook
}

const FALLBACK: ViewScope = { conversationId: null, sources: new SourceBook() }

export const ViewScopeContext = createContext<ViewScope>(FALLBACK)

/** The view a component is drawn in. */
export function useViewScope(): ViewScope {
  return useContext(ViewScopeContext)
}

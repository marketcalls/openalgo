/** A tab of a bot's panel, under its hero. */
export type PanelTab = 'details' | 'journal'

export const PANEL_TABS: ReadonlyArray<{ tab: PanelTab; label: string }> = [
  { tab: 'details', label: 'Details' },
  { tab: 'journal', label: 'Journal' },
]

/** What a bot's panel shows: a tab, and the pages opened over it, the last on top. */
export interface PanelView {
  tab: PanelTab
  pages: PanelPage[]
}

/** A page of a bot's panel, opened over its details. */
export type PanelPage =
  | 'settings'
  | 'instructions'
  | 'tools'
  | 'connectors'
  | 'skills'
  | 'history'

/** The pages the built-in bot has too: the rest are a created bot's alone. */
export const BUILTIN_PAGES: ReadonlySet<PanelPage> = new Set<PanelPage>(['skills'])

export const PAGE_TITLES: Record<PanelPage, string> = {
  settings: 'Settings',
  instructions: 'Instructions',
  tools: 'Tools',
  connectors: 'Connectors',
  skills: 'Skills',
  history: 'History',
}

/**
 * The view a `settings` address parameter opens: `details` is the details tab,
 * where May place orders is; `tools`, `connectors` and `skills` open their pages over it.
 * Null for any other value.
 *
 * @param value - The parameter as the address carries it.
 */
export function viewForSettings(value: string | null): PanelView | null {
  if (value === 'details') return { tab: 'details', pages: [] }
  if (value === 'tools' || value === 'connectors' || value === 'skills')
    return { tab: 'details', pages: [value] }
  return null
}

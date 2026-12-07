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
  | 'history'
  | 'routines'

export const PAGE_TITLES: Record<PanelPage, string> = {
  settings: 'Settings',
  instructions: 'Instructions',
  tools: 'Tools',
  connectors: 'Connectors',
  history: 'History',
  routines: 'Routines',
}

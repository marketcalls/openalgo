/**
 * The top of the agent sidebar: the control that collapses it, a Search pill,
 * then round icons for the Inbox, Automations and a new chat. Collapsed, the
 * same icons stand in a column and Search is an icon that expands the sidebar
 * with the pill focused.
 */

import { CalendarClock, PanelLeftClose, PanelLeftOpen, Plus, Search, X } from 'lucide-react'
import type { Ref } from 'react'
import { useMatch } from 'react-router'
import type { BotListing } from '@/api/agent'
import { automationsPath } from '@/lib/agent/automations'
import { SEARCH_KEYS } from '@/lib/agent/searchShortcut'
import { InboxButton } from './Inbox'
import { SidebarIconButton, SidebarIconLink } from './SidebarIconButton'

const SEARCH_LABEL = 'Search chats'

interface SearchPillProps {
  query: string
  onQuery: (query: string) => void
  onClear: () => void
  inputRef: Ref<HTMLInputElement>
}

function SearchPill({ query, onQuery, onClear, inputRef }: SearchPillProps) {
  return (
    <div className="flex h-9 min-w-0 flex-1 items-center gap-1.5 rounded-full bg-muted ps-2.5 pe-1 text-muted-foreground focus-within:ring-[3px] focus-within:ring-ring/50">
      {!query && <Search className="h-3.5 w-3.5 shrink-0" aria-hidden />}
      <input
        ref={inputRef}
        type="search"
        value={query}
        onChange={(event) => onQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Escape') return
          event.preventDefault()
          onQuery('')
          event.currentTarget.blur()
        }}
        placeholder="Search"
        aria-label={SEARCH_LABEL}
        title={`${SEARCH_LABEL} (${SEARCH_KEYS})`}
        className="min-w-0 flex-1 bg-transparent text-[13px] text-foreground outline-none placeholder:text-muted-foreground [&::-webkit-search-cancel-button]:hidden"
      />
      {query && (
        <button
          type="button"
          onClick={onClear}
          aria-label="Clear the search"
          title="Clear"
          className="flex size-6 shrink-0 items-center justify-center rounded-full outline-none hover:bg-background hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </div>
  )
}

interface PageIconsProps {
  bots: BotListing
  busy: boolean
  /** Open a stored conversation an Inbox item belongs to. */
  onOpenChat: (conversationId: number) => void
  onNewChat: () => void
}

/** Inbox, Automations and New chat, in that order, laid out by the caller. */
function PageIcons({ bots, busy, onOpenChat, onNewChat }: PageIconsProps) {
  const onAutomations = useMatch('/agent/automations/*') !== null
  return (
    <>
      <InboxButton bots={bots} busy={busy} onOpenChat={onOpenChat} />
      <SidebarIconLink to={automationsPath('all')} label="Automations" active={onAutomations}>
        <CalendarClock className="h-4 w-4" aria-hidden />
      </SidebarIconLink>
      <SidebarIconButton label="New chat" onClick={onNewChat} disabled={busy}>
        <Plus className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
    </>
  )
}

interface SidebarTopRowProps extends PageIconsProps {
  query: string
  onQuery: (query: string) => void
  onClearSearch: () => void
  searchRef: Ref<HTMLInputElement>
  onCollapse: () => void
}

export function SidebarTopRow({
  query,
  onQuery,
  onClearSearch,
  searchRef,
  onCollapse,
  ...icons
}: SidebarTopRowProps) {
  return (
    <div className="flex shrink-0 items-center gap-0.5 px-2 py-2.5">
      <SidebarIconButton label="Hide conversations" onClick={onCollapse}>
        <PanelLeftClose className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <SearchPill query={query} onQuery={onQuery} onClear={onClearSearch} inputRef={searchRef} />
      <PageIcons {...icons} />
    </div>
  )
}

interface SidebarTopRailProps extends PageIconsProps {
  onExpand: () => void
  /** Expand the sidebar with the Search pill focused. */
  onSearch: () => void
}

export function SidebarTopRail({ onExpand, onSearch, ...icons }: SidebarTopRailProps) {
  return (
    <div className="flex flex-col items-center gap-1">
      <SidebarIconButton label="Show conversations" onClick={onExpand}>
        <PanelLeftOpen className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <SidebarIconButton label={SEARCH_LABEL} keys={SEARCH_KEYS} onClick={onSearch}>
        <Search className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <PageIcons {...icons} />
    </div>
  )
}

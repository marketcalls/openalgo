/**
 * The top of the agent sidebar: the control that collapses it, a Search pill,
 * then round icons for the Inbox, Automations and a new chat. Collapsed, the
 * same icons stand in a column and Search is an icon that expands the sidebar
 * with the pill focused.
 */

import { CalendarClock, PanelLeftClose, PanelLeftOpen, Plus, Search, X } from 'lucide-react'
import type { Ref } from 'react'
import type { BotListing } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { automationsPath } from '@/lib/agent/automations'
import { SEARCH_ARIA_KEYS, SEARCH_KEYS } from '@/lib/agent/searchShortcut'
import { cn } from '@/lib/utils'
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
    <div className="@container relative min-w-0 flex-1">
      {!query && (
        <Search
          className="pointer-events-none absolute top-1/2 left-2.5 h-4 w-4 -translate-y-1/2 text-text-3 @max-[5.5rem]:hidden"
          aria-hidden
        />
      )}
      <Input
        ref={inputRef}
        type="search"
        value={query}
        onChange={(event) => onQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || !query) return
          event.preventDefault()
          onClear()
        }}
        placeholder="Search"
        aria-label={SEARCH_LABEL}
        aria-keyshortcuts={SEARCH_ARIA_KEYS}
        title={`${SEARCH_LABEL} (${SEARCH_KEYS})`}
        className={cn(
          'rounded-full max-md:h-11 [&::-webkit-search-cancel-button]:hidden',
          query ? 'pe-8' : 'ps-8 pe-2 @max-[5.5rem]:ps-3'
        )}
      />
      {query && (
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          onClick={onClear}
          aria-label="Clear the search"
          title="Clear"
          className="absolute top-1/2 right-1 size-6 -translate-y-1/2 rounded-full text-text-3 max-md:size-9"
        >
          <X className="h-4 w-4" aria-hidden />
        </Button>
      )}
    </div>
  )
}

interface PageIconsProps {
  /** The phone's folded row: Automations and New chat wait in the open list. */
  folded?: boolean
  bots: BotListing
  busy: boolean
  /** Open a stored conversation an Inbox item belongs to. */
  onOpenChat: (conversationId: number) => void
  onNewChat: () => void
}

/** Inbox, Automations and New chat, in that order, laid out by the caller. */
function PageIcons({ folded = false, bots, busy, onOpenChat, onNewChat }: PageIconsProps) {
  return (
    <>
      <InboxButton bots={bots} busy={busy} onOpenChat={onOpenChat} />
      <SidebarIconLink to={automationsPath('all')} label="Automations" phoneHidden={folded}>
        <CalendarClock className="h-4 w-4" aria-hidden />
      </SidebarIconLink>
      <SidebarIconButton label="New chat" onClick={onNewChat} disabled={busy} phoneHidden={folded}>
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
    <div className="flex h-11 shrink-0 items-center gap-1 border-b border-line px-2 [--tw-border-style:var(--rule-style)] max-md:h-14">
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
    <div className="flex flex-col items-center gap-1 max-md:flex-row">
      <SidebarIconButton label="Show conversations" onClick={onExpand}>
        <PanelLeftOpen className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <SidebarIconButton
        label={SEARCH_LABEL}
        keys={SEARCH_KEYS}
        aria-keyshortcuts={SEARCH_ARIA_KEYS}
        onClick={onSearch}
        phoneHidden
      >
        <Search className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <PageIcons folded {...icons} />
    </div>
  )
}

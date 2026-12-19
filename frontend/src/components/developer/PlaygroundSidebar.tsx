import { ChevronDown, ChevronRight, Copy, Eye, EyeOff, Key, Search } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

export interface PlaygroundEndpoint {
  name: string
  path: string
  method: 'GET' | 'POST' | 'WS'
  body?: Record<string, unknown>
  params?: Record<string, unknown>
  description?: string
}

interface PlaygroundSidebarProps {
  isSidebarOpen: boolean
  searchQuery: string
  onSearchQueryChange: (query: string) => void
  filteredEndpoints: Record<string, PlaygroundEndpoint[]>
  collapsedCategories: Set<string>
  onToggleCategory: (category: string) => void
  /** The path of the open tab's endpoint, marked in the list. */
  activePath?: string
  onSelectEndpoint: (endpoint: PlaygroundEndpoint) => void
  apiKey: string
  showApiKey: boolean
  onToggleApiKey: () => void
  onCopyApiKey: () => void
}

/**
 * The Playground's endpoint list: search, the endpoints by category, and the
 * API key bar at the foot. The key stays masked until the trader shows it,
 * exactly as the page always had it.
 */
export function PlaygroundSidebar({
  isSidebarOpen,
  searchQuery,
  onSearchQueryChange,
  filteredEndpoints,
  collapsedCategories,
  onToggleCategory,
  activePath,
  onSelectEndpoint,
  apiKey,
  showApiKey,
  onToggleApiKey,
  onCopyApiKey,
}: PlaygroundSidebarProps) {
  return (
    <>
      {/* On a phone the list is a 320 sheet on the overlay ground, from under
          the first band to the foot, over a scrim that dims the page. The
          scrim lets taps through: closing the sheet on a tap is behaviour
          that waits on the owner (P6), so the toggle still closes it. */}
      {isSidebarOpen && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-x-0 top-14 bottom-0 z-40 bg-[var(--scrim)] md:hidden"
        />
      )}
      <div
        className={cn(
          'flex w-56 shrink-0 flex-col overflow-hidden border-r border-line bg-surface [--tw-border-style:var(--rule-style)]',
          'transition-transform duration-200',
          'max-md:fixed max-md:top-14 max-md:bottom-0 max-md:left-0 max-md:z-50 max-md:w-80 max-md:max-w-[calc(100vw-3rem)] max-md:bg-overlay max-md:shadow-[var(--overlay-shadow)]',
          isSidebarOpen ? 'translate-x-0' : '-translate-x-full absolute h-full z-50'
        )}
      >
        {/* Search */}
        <div className="shrink-0 p-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
            <Input
              placeholder="search here"
              className="pl-8 max-md:h-11"
              value={searchQuery}
              onChange={(e) => onSearchQueryChange(e.target.value)}
            />
          </div>
        </div>

        {/* Endpoints List */}
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="pb-2">
            {Object.entries(filteredEndpoints).map(([category, eps]) => (
              <div key={category} className="mb-1">
                <button
                  type="button"
                  className="flex h-7 w-full items-center gap-1.5 px-3 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase outline-ring font-stretch-[90%] hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 max-md:h-11"
                  onClick={() => onToggleCategory(category)}
                >
                  {collapsedCategories.has(category) ? (
                    <ChevronRight className="size-3.5" />
                  ) : (
                    <ChevronDown className="size-3.5" />
                  )}
                  {category}
                </button>

                {!collapsedCategories.has(category) && (
                  <div>
                    {eps.map((endpoint) => {
                      const isCurrent = activePath === endpoint.path
                      return (
                        <button
                          type="button"
                          key={`${endpoint.method} ${endpoint.path} ${endpoint.name}`}
                          className={cn(
                            'relative flex h-7 w-full items-center gap-2 pr-2 pl-5 text-left text-xs outline-ring transition-colors hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 max-md:h-11 max-md:text-sm',
                            isCurrent
                              ? 'bg-raised text-foreground before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-brand'
                              : 'text-text-2'
                          )}
                          onClick={() => onSelectEndpoint(endpoint)}
                        >
                          <Badge variant="secondary" className="shrink-0 font-mono">
                            {endpoint.method}
                          </Badge>
                          <span className="truncate">{endpoint.name}</span>
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* API Key Section */}
        <div className="flex shrink-0 items-center gap-1 border-t border-line py-1 pr-1 pl-3 [--tw-border-style:var(--rule-style)]">
          <Key className="size-3.5 shrink-0 text-text-3" />
          <Input
            type={showApiKey ? 'text' : 'password'}
            value={apiKey}
            readOnly
            className="h-7 min-w-0 flex-1 border-none bg-transparent px-1 font-mono text-xs text-text-2 max-md:h-11"
            placeholder="No API key"
          />
          <Button
            variant="ghost"
            size="icon-sm"
            className="max-md:size-11"
            onClick={onToggleApiKey}
            aria-label={showApiKey ? 'Hide API key' : 'Show API key'}
          >
            {showApiKey ? <EyeOff /> : <Eye />}
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            className="max-md:size-11"
            onClick={onCopyApiKey}
            aria-label="Copy API key"
          >
            <Copy />
          </Button>
        </div>
      </div>
    </>
  )
}

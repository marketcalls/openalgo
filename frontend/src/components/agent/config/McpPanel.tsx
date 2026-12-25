import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useNavigate } from 'react-router'
import { agentErrorMessage, agentQueryKeys, getSettings, updateSettings } from '@/api/agent'
import { connectorPagePath, getMcpConnectors, mcpErrorMessage, mcpQueryKeys } from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { McpConnectorCard } from './McpConnectorCard'
import { McpConnectorDialog } from './McpConnectorDialog'
import { type ConnectorEntry, connectorEntries, matchesSearch } from './mcpConnectors'
import { SettingsGroup, SettingsItem } from './SettingsList'

function ConnectorsSwitch({ listedEnabled }: { listedEnabled: boolean | undefined }) {
  const queryClient = useQueryClient()
  const [switchError, setSwitchError] = useState<string | null>(null)
  const settings = useQuery({
    queryKey: agentQueryKeys.settings(),
    queryFn: getSettings,
  })
  const save = useMutation({
    mutationFn: (enabled: boolean) => updateSettings({ mcp_enabled: enabled }),
    onMutate: () => setSwitchError(null),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.settings() })
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setSwitchError(agentErrorMessage(cause, 'OpenAlgo could not change the connectors switch.')),
  })
  const enabled = save.isPending
    ? (save.variables ?? false)
    : (settings.data?.data.mcp_enabled ?? listedEnabled ?? false)

  return (
    <div>
      <SettingsItem
        title="Let the agent use connectors"
        status={
          enabled
            ? { tone: 'ready', text: 'On · The ones switched on below' }
            : { tone: null, text: 'Off · The agent answers from your broker alone' }
        }
        control={
          <Switch
            checked={enabled}
            disabled={settings.isLoading || save.isPending}
            onCheckedChange={(next) => save.mutate(next)}
            aria-label="Let the agent use connectors"
          />
        }
      />
      {switchError ? (
        <p role="alert" className="px-3 pb-4 text-sm text-loss md:px-4">
          {switchError}
        </p>
      ) : null}
    </div>
  )
}

function CardSection({
  label,
  entries,
  empty,
  headingId,
}: {
  label: string
  entries: ConnectorEntry[]
  empty: string | null
  headingId: string
}) {
  if (entries.length === 0 && !empty) return null
  return (
    <section aria-labelledby={headingId} className="space-y-2">
      <h3
        id={headingId}
        tabIndex={-1}
        className="text-sm font-semibold text-foreground outline-none"
      >
        {label}
      </h3>
      {entries.length === 0 ? (
        <p className="text-sm text-text-2">{empty}</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {entries.map((entry) => (
            <McpConnectorCard key={`${entry.kind}/${entry.name}`} entry={entry} />
          ))}
        </ul>
      )}
    </section>
  )
}

function AddMenu({
  canBrowse,
  atLimit,
  onCustom,
  onBrowse,
}: {
  canBrowse: boolean
  atLimit: boolean
  onCustom: () => void
  onBrowse: () => void
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button type="button" size="sm" className="shrink-0 max-md:h-11">
          Add connector
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem disabled={atLimit} onSelect={onCustom}>
          Add custom connector
        </DropdownMenuItem>
        <DropdownMenuItem disabled={!canBrowse} onSelect={onBrowse}>
          Browse built-in connectors
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** The Connectors section: the switch, then every connector as a card that opens its page. */
export function McpPanel() {
  const navigate = useNavigate()
  const searchId = useId()
  const addedId = useId()
  const availableId = useId()
  const [adding, setAdding] = useState(false)
  const [query, setQuery] = useState('')
  const listing = useQuery({
    queryKey: mcpQueryKeys.list(),
    queryFn: getMcpConnectors,
    retry: false,
  })

  const entries = listing.data ? connectorEntries(listing.data) : []
  const shown = entries.filter((entry) => matchesSearch(entry, query))
  const customs = entries.filter((entry) => entry.kind === 'custom').length
  const atLimit = listing.isSuccess && customs >= listing.data.max_custom
  const available = entries.filter((entry) => !entry.added)
  const searching = query.trim() !== ''
  const browse = () => {
    setQuery('')
    requestAnimationFrame(() => {
      const heading = document.getElementById(availableId)
      heading?.scrollIntoView({ block: 'start' })
      heading?.focus()
    })
  }

  return (
    <>
      <SettingsGroup
        label="Connectors (MCP)"
        footnote="Each connector's Permissions tab sets which tools run without asking, which ask you first and which are blocked. Orders are placed only by OpenAlgo's own order tools, with your approval."
      >
        <ConnectorsSwitch listedEnabled={listing.data?.enabled} />
      </SettingsGroup>

      {/* Under the group, the search and the cards sit on the section's inset. */}
      <div className="space-y-6 px-3 md:px-4">
        <div className="flex flex-wrap items-center gap-3">
          <label htmlFor={searchId} className="sr-only">
            Search connectors
          </label>
          <Input
            id={searchId}
            type="search"
            value={query}
            placeholder="Search connectors"
            autoComplete="off"
            className="min-w-0 flex-1 max-md:h-11 sm:max-w-xs"
            onChange={(event) => setQuery(event.target.value)}
          />
          <div className="ml-auto">
            <AddMenu
              canBrowse={available.length > 0}
              atLimit={atLimit}
              onCustom={() => setAdding(true)}
              onBrowse={browse}
            />
          </div>
        </div>
        {atLimit ? (
          <p className="text-xs text-text-3">
            You have {customs} custom connectors, the most OpenAlgo keeps. Remove one to add
            another.
          </p>
        ) : null}

        {listing.isLoading ? (
          <div className="space-y-2" aria-busy="true">
            <span className="sr-only">Loading the connectors</span>
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </div>
        ) : null}

        {listing.isError ? (
          <div role="alert" className="flex flex-wrap items-center gap-3">
            <p className="min-w-0 flex-1 text-sm text-loss">
              {mcpErrorMessage(listing.error, 'OpenAlgo could not list the connectors.')}
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                void listing.refetch()
              }}
            >
              Try again
            </Button>
          </div>
        ) : null}

        {listing.isSuccess ? (
          <>
            <CardSection
              label="Added"
              headingId={addedId}
              entries={shown.filter((entry) => entry.added)}
              empty={searching ? 'None of your connectors match.' : 'No connectors added yet.'}
            />
            <CardSection
              label="Available"
              headingId={availableId}
              entries={shown.filter((entry) => !entry.added)}
              empty={null}
            />
            {searching && shown.length === 0 ? (
              <p className="text-sm text-text-2">No connector matches "{query.trim()}".</p>
            ) : null}
          </>
        ) : null}
      </div>

      {adding ? (
        <McpConnectorDialog
          onClose={() => setAdding(false)}
          onAdded={(connector) => {
            setAdding(false)
            navigate(`${connectorPagePath(connector)}?tab=permissions`)
          }}
        />
      ) : null}
    </>
  )
}

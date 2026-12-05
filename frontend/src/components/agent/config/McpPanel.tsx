import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { agentErrorMessage, agentQueryKeys, getSettings, updateSettings } from '@/api/agent'
import { getMcpConnectors, mcpErrorMessage, mcpQueryKeys } from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { McpConnectorDialog } from './McpConnectorDialog'
import { BuiltinConnectorRow, CustomConnectorRow, ModuleConnectorRow } from './McpConnectorRows'
import { SettingsEmptyRow, SettingsGroup, SettingsItem } from './SettingsList'

type DialogState = { mode: 'closed' } | { mode: 'add' } | { mode: 'edit'; key: string }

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
        <p role="alert" className="px-4 pb-4 text-sm text-destructive">
          {switchError}
        </p>
      ) : null}
    </div>
  )
}

export function McpPanel() {
  const [dialog, setDialog] = useState<DialogState>({ mode: 'closed' })
  const listing = useQuery({
    queryKey: mcpQueryKeys.list(),
    queryFn: getMcpConnectors,
    retry: false,
  })

  const servers = listing.data?.servers ?? []
  const builtins = servers.filter((server) => server.source === 'builtin')
  const modules = servers.filter((server) => server.source === 'module')
  const customs = servers.filter((server) => server.source === 'custom')
  const takenKeys = servers.map((server) => server.key)
  const editing =
    dialog.mode === 'edit' ? customs.find((server) => server.key === dialog.key) : undefined
  const close = () => setDialog({ mode: 'closed' })
  const atLimit = listing.isSuccess && customs.length >= listing.data.max_custom

  return (
    <>
      <SettingsGroup
        label="Connectors (MCP)"
        footnote="A connector's tool runs without asking only if it is built in, a reviewed read-only tool, or one you ticked as trusted. Every other call shows you the request first. Orders are placed only by OpenAlgo's own order tools, with your approval."
      >
        <ConnectorsSwitch listedEnabled={listing.data?.enabled} />

        {listing.isLoading ? (
          <div className="space-y-2 px-4 py-3" aria-busy="true">
            <span className="sr-only">Loading the connectors</span>
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-4 w-32" />
          </div>
        ) : null}

        {listing.isError ? (
          <div role="alert" className="flex flex-wrap items-center gap-3 px-4 py-3">
            <p className="min-w-0 flex-1 text-sm text-destructive">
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

        {builtins.map((connector) => (
          <BuiltinConnectorRow key={connector.key} connector={connector} />
        ))}
        {modules.map((connector) => (
          <ModuleConnectorRow key={connector.key} connector={connector} />
        ))}
        {customs.map((connector) => (
          <CustomConnectorRow
            key={connector.key}
            connector={connector}
            onEdit={(row) => setDialog({ mode: 'edit', key: row.key })}
          />
        ))}
        {listing.isSuccess && servers.length === 0 ? (
          <SettingsEmptyRow>No connectors yet.</SettingsEmptyRow>
        ) : null}

        {listing.isSuccess ? (
          <SettingsItem
            title="Add a connector"
            status={{
              tone: null,
              text: atLimit
                ? `You have ${customs.length}, the most OpenAlgo keeps. Delete one to add another.`
                : 'From its https address, a claude mcp add line, an mcpServers block or a connector.json',
            }}
            control={
              <Button
                type="button"
                size="sm"
                className="shrink-0"
                disabled={atLimit}
                onClick={() => setDialog({ mode: 'add' })}
              >
                Add connector
              </Button>
            }
          />
        ) : null}
      </SettingsGroup>

      {dialog.mode === 'add' ? <McpConnectorDialog takenKeys={takenKeys} onClose={close} /> : null}
      {editing ? (
        <McpConnectorDialog
          key={editing.key}
          connector={editing}
          takenKeys={takenKeys}
          onClose={close}
        />
      ) : null}
    </>
  )
}

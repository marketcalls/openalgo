import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useState } from 'react'
import { agentErrorMessage, agentQueryKeys, getSettings, updateSettings } from '@/api/agent'
import { getMcpConnectors, type McpConnector, mcpErrorMessage, mcpQueryKeys } from '@/api/agentMcp'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { McpConnectorDialog } from './McpConnectorDialog'
import { BuiltinConnectorRow, CustomConnectorRow, ModuleConnectorRow } from './McpConnectorRows'

type DialogState = { mode: 'closed' } | { mode: 'add' } | { mode: 'edit'; key: string }

function Group({
  id,
  title,
  note,
  action,
  children,
}: {
  id: string
  title: string
  note: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section aria-labelledby={id} className="space-y-2">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h3 id={id} className="text-sm font-semibold">
            {title}
          </h3>
          <p className="text-xs text-muted-foreground">{note}</p>
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

function Rows({ children }: { children: ReactNode }) {
  return <div className="divide-y divide-border rounded-lg border border-border">{children}</div>
}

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
    <>
      <div className="flex items-start gap-3 rounded-lg border border-border p-4">
        <Switch
          id="agent-mcp-enabled"
          checked={enabled}
          disabled={settings.isLoading || save.isPending}
          onCheckedChange={(next) => save.mutate(next)}
          aria-describedby="agent-mcp-help"
        />
        <div className="min-w-0 flex-1">
          <Label htmlFor="agent-mcp-enabled" className="text-sm font-medium">
            Let the agent use connectors
          </Label>
          <p id="agent-mcp-help" className="mt-1 text-sm text-muted-foreground">
            {enabled
              ? 'The agent can use the connectors switched on below. Takes effect on the next message.'
              : 'Connectors are off, so the agent answers from your broker alone. The switches below are kept for when you turn this back on.'}
          </p>
        </div>
      </div>
      {switchError ? (
        <Alert variant="destructive">
          <AlertDescription>{switchError}</AlertDescription>
        </Alert>
      ) : null}
    </>
  )
}

function ListingProblem({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertDescription className="space-y-2">
        <p>{mcpErrorMessage(error, 'OpenAlgo could not list the connectors.')}</p>
        <Button type="button" size="sm" variant="outline" onClick={onRetry}>
          Try again
        </Button>
      </AlertDescription>
    </Alert>
  )
}

function CustomConnectors({
  customs,
  maxCustom,
  onAdd,
  onEdit,
}: {
  customs: McpConnector[]
  maxCustom: number
  onAdd: () => void
  onEdit: (connector: McpConnector) => void
}) {
  const atLimit = customs.length >= maxCustom
  const addButton = (
    <Button type="button" size="sm" disabled={atLimit} onClick={onAdd}>
      Add connector
    </Button>
  )
  return (
    <Group
      id="agent-mcp-custom"
      title="Added by you"
      note={
        atLimit
          ? `You have ${customs.length} connectors, the most OpenAlgo keeps. Delete one to add another.`
          : 'Saved off. Each one must pass a test before it can be switched on, and none of its tools is trusted until you tick it.'
      }
      action={customs.length > 0 ? addButton : undefined}
    >
      {customs.length > 0 ? (
        <Rows>
          {customs.map((connector) => (
            <CustomConnectorRow key={connector.key} connector={connector} onEdit={onEdit} />
          ))}
        </Rows>
      ) : (
        <div className="space-y-3 rounded-lg border border-dashed border-border p-4">
          <p className="text-sm text-muted-foreground">
            No connectors added yet. Add one from its https address, a claude mcp add line, an
            mcpServers block or a vendor's connector.json.
          </p>
          {addButton}
        </div>
      )}
    </Group>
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

  return (
    <section aria-labelledby="agent-mcp-heading" className="space-y-4">
      <div>
        <h2 id="agent-mcp-heading" className="text-base font-semibold">
          Connectors
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Data services the agent can ask beside your broker, over MCP. A tool runs without asking
          you only if it is a built-in or reviewed read-only tool, or one you ticked as trusted.
          Every other call stops and shows you the exact request first. Orders are placed only by
          OpenAlgo's own order tools, with your approval.
        </p>
      </div>

      <ConnectorsSwitch listedEnabled={listing.data?.enabled} />

      {listing.isLoading ? (
        <div className="space-y-2" aria-busy="true">
          <span className="sr-only">Loading the connectors</span>
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : null}

      {listing.isError ? (
        <ListingProblem
          error={listing.error}
          onRetry={() => {
            void listing.refetch()
          }}
        />
      ) : null}

      {builtins.length > 0 ? (
        <Group
          id="agent-mcp-builtin"
          title="Built in"
          note="Part of OpenAlgo, on from the first run, and read only."
        >
          <Rows>
            {builtins.map((connector) => (
              <BuiltinConnectorRow key={connector.key} connector={connector} />
            ))}
          </Rows>
        </Group>
      ) : null}

      {modules.length > 0 ? (
        <Group
          id="agent-mcp-modules"
          title="From vendors"
          note="Reviewed modules that ship with OpenAlgo. Each is off until you switch it on."
        >
          <Rows>
            {modules.map((connector) => (
              <ModuleConnectorRow key={connector.key} connector={connector} />
            ))}
          </Rows>
        </Group>
      ) : null}

      {listing.isSuccess ? (
        <CustomConnectors
          customs={customs}
          maxCustom={listing.data.max_custom}
          onAdd={() => setDialog({ mode: 'add' })}
          onEdit={(row) => setDialog({ mode: 'edit', key: row.key })}
        />
      ) : null}

      {dialog.mode === 'add' ? <McpConnectorDialog takenKeys={takenKeys} onClose={close} /> : null}
      {editing ? (
        <McpConnectorDialog
          key={editing.key}
          connector={editing}
          takenKeys={takenKeys}
          onClose={close}
        />
      ) : null}
    </section>
  )
}

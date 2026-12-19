import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Loader2,
  RefreshCw,
  Save,
  Search,
  ShieldAlert,
} from 'lucide-react'
import type * as React from 'react'
import { Fragment, useEffect, useMemo, useState } from 'react'
import { adminApi } from '@/api/admin'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { FilterBar } from '@/components/ui/filter-bar'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { MCPAuditEntry, MCPSettings, OAuthClient } from '@/types/admin'
import { showToast } from '@/utils/toast'
import {
  AdminBand,
  AdminPage,
  AdminPanel,
  BAND_BUTTON,
  BackToAdmin,
  MICRO,
  PanelNote,
  RULE,
  TABLE_INSET,
} from './AdminParts'

const RESTART_PENDING_KEY = 'mcp_restart_pending_settings'

function settingsEqual(a: MCPSettings, b: MCPSettings): boolean {
  return (
    a.http_enabled === b.http_enabled &&
    a.public_url === b.public_url &&
    a.require_approval === b.require_approval &&
    a.write_scope_enabled === b.write_scope_enabled
  )
}

const SCOPE_FILTERS = [
  { value: '__all', label: 'All scopes' },
  { value: 'read:market', label: 'read:market' },
  { value: 'read:account', label: 'read:account' },
  { value: 'write:orders', label: 'write:orders' },
]

const OUTCOME_FILTERS = [
  { value: '__all', label: 'All outcomes' },
  { value: 'success', label: 'success' },
  { value: 'error', label: 'error' },
  { value: 'bad_arguments', label: 'bad_arguments' },
]

function UnknownAddressWarning({ client }: { client: OAuthClient }) {
  if (client.approved || client.revoked_at || client.unknown_redirect_hosts.length === 0) {
    return null
  }
  return (
    <Alert variant="warning">
      <AlertTriangle aria-hidden="true" />
      <AlertTitle>Not the address of a known AI app</AlertTitle>
      <AlertDescription>
        {client.unknown_redirect_hosts.join(', ')} is not Claude, ChatGPT, OpenAI or a tool on your
        own computer. Approve only if you added this connector yourself in the last few minutes.
      </AlertDescription>
    </Alert>
  )
}

/** One fact about a client: the label in text-2, the value in mono. */
function ClientFact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <span className="text-text-2">{label} </span>
      <span className="text-foreground font-mono wrap-anywhere">{children}</span>
    </div>
  )
}

function ClientCard({
  client,
  busy,
  onApprove,
  onRevoke,
}: {
  client: OAuthClient
  busy: boolean
  onApprove: () => void
  onRevoke: () => void
}) {
  const status = client.revoked_at ? 'revoked' : client.approved ? 'approved' : 'pending'
  const badgeVariant = client.revoked_at
    ? 'status-off'
    : client.approved
      ? 'status-done'
      : 'status-warning'

  // The facts and the warning come before the buttons in reading order, so the warning is
  // read before Approve; from 768 the buttons are drawn at the top right of the row.
  return (
    <div className="border-grid grid grid-cols-1 gap-x-4 gap-y-1.5 border-b px-(--card-pad) py-3 last:border-b-0 md:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0 md:col-start-1 md:row-start-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-foreground text-sm leading-5 font-semibold">
            {client.client_name}
          </span>
          <Badge variant={badgeVariant}>{status}</Badge>
          {client.is_public ? <Badge variant="outline">public client</Badge> : null}
        </div>
        <div className="text-text-3 font-mono text-xs leading-4 break-all">{client.client_id}</div>
      </div>

      <div className="text-sm leading-5 md:col-span-2">
        <span className="text-text-2">Sends the sign-in back to </span>
        <span className="text-foreground font-mono font-semibold break-all">
          {client.redirect_hosts.join(', ')}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-x-4 gap-y-0.5 text-xs leading-4 md:col-span-2 md:grid-cols-2">
        <ClientFact label="Scopes requested:">
          {client.scopes_requested.length > 0 ? client.scopes_requested.join(', ') : '--'}
        </ClientFact>
        <ClientFact label="Created:">
          {client.created_at ? new Date(client.created_at).toLocaleString() : '--'}
        </ClientFact>
        {client.approved_at ? (
          <ClientFact label="Approved:">{new Date(client.approved_at).toLocaleString()}</ClientFact>
        ) : null}
        {client.revoked_at ? (
          <ClientFact label="Revoked:">{new Date(client.revoked_at).toLocaleString()}</ClientFact>
        ) : null}
        {client.last_used_at ? (
          <ClientFact label="Last used:">
            {new Date(client.last_used_at).toLocaleString()}
          </ClientFact>
        ) : null}
      </div>

      <div className="text-xs leading-4 md:col-span-2">
        <ClientFact label="Redirect URIs:">{client.redirect_uris.join(', ')}</ClientFact>
      </div>

      <div className="pt-1 empty:hidden md:col-span-2">
        <UnknownAddressWarning client={client} />
      </div>

      {!client.revoked_at ? (
        <div className="flex gap-2 pt-1 *:flex-1 md:col-start-2 md:row-start-1 md:pt-0 md:*:flex-none">
          {!client.approved ? (
            <Button
              size="sm"
              variant="secondary"
              className="max-md:h-11"
              onClick={onApprove}
              disabled={busy}
            >
              {busy ? (
                <Loader2 className="animate-spin motion-reduce:animate-none" />
              ) : (
                <CheckCircle2 />
              )}
              Approve
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="danger-outline"
            className="max-md:h-11"
            onClick={onRevoke}
            disabled={busy}
          >
            <Ban />
            Revoke
          </Button>
        </div>
      ) : null}
    </div>
  )
}

/** A list of clients under its panel, or the sentence for none. */
function ClientList({ empty, children }: { empty: string | null; children: React.ReactNode }) {
  return empty ? (
    <p className="text-text-2 px-(--card-pad) py-4 text-sm leading-5">{empty}</p>
  ) : (
    <div>{children}</div>
  )
}

/** One count in the strip: the label, the figure, and what it counts. */
function Count({
  label,
  value,
  caption,
  attention = false,
}: {
  label: string
  value: number
  caption: string
  attention?: boolean
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-1 flex-col gap-0.5 border-r border-line px-3 py-2.5 last:border-r-0 xl:px-4',
        RULE
      )}
    >
      <div className={cn(MICRO, 'flex items-center gap-1.5')}>
        {attention ? (
          <span aria-hidden="true" className="bg-warning size-1.5 shrink-0 rounded-full" />
        ) : null}
        {label}
      </div>
      <div className="text-foreground font-mono text-lg leading-6 font-semibold">{value}</div>
      <div className="text-text-2 text-xs leading-4">{caption}</div>
    </div>
  )
}

export default function RemoteMcp() {
  const [loading, setLoading] = useState(true)
  const [mcpEnabled, setMcpEnabled] = useState(false)
  const [clients, setClients] = useState<OAuthClient[]>([])
  const [summary, setSummary] = useState({ pending: 0, approved: 0, revoked: 0 })
  const [audit, setAudit] = useState<MCPAuditEntry[]>([])
  const [auditTotal, setAuditTotal] = useState(0)
  const [auditTool, setAuditTool] = useState('')
  const [auditScope, setAuditScope] = useState('__all')
  const [auditOutcome, setAuditOutcome] = useState('__all')
  const [busyClient, setBusyClient] = useState<string | null>(null)
  const [revokeTarget, setRevokeTarget] = useState<OAuthClient | null>(null)
  const [killSwitchOpen, setKillSwitchOpen] = useState(false)
  const [killSwitchBusy, setKillSwitchBusy] = useState(false)
  /** The open audit row, by its key: an index would open another call after a refresh. */
  const [expandedAudit, setExpandedAudit] = useState<string | null>(null)

  // Settings card state — runtime values, the user's pending edits, and a
  // "restart required" tracker that survives page reloads. We persist the
  // settings the user last saved in localStorage; on every load we compare
  // them with the runtime values returned by GET /admin/api/mcp/settings.
  // If they match the runtime, the service was restarted and changes took
  // effect — clear the banner.
  const [settings, setSettings] = useState<MCPSettings | null>(null)
  const [pendingSettings, setPendingSettings] = useState<MCPSettings | null>(null)
  const [savingSettings, setSavingSettings] = useState(false)
  const [restartPending, setRestartPending] = useState<MCPSettings | null>(null)

  const loadAll = async () => {
    setLoading(true)
    try {
      const [clientsRes, auditRes, settingsRes] = await Promise.all([
        adminApi.getOAuthClients(),
        adminApi.getMCPAudit({ limit: 100 }),
        adminApi.getMCPSettings(),
      ])
      setMcpEnabled(clientsRes.mcp_enabled)
      setClients(clientsRes.clients)
      setSummary(clientsRes.summary)
      setAudit(auditRes.data)
      setAuditTotal(auditRes.total_in_window)
      setSettings(settingsRes.settings)
      setPendingSettings(settingsRes.settings)

      // Reconcile saved-but-not-applied state stored in localStorage
      // against what the running process actually reports back.
      const stored = localStorage.getItem(RESTART_PENDING_KEY)
      if (stored) {
        try {
          const parsed = JSON.parse(stored) as MCPSettings
          if (settingsEqual(parsed, settingsRes.settings)) {
            // Service was restarted — runtime now matches what was saved.
            localStorage.removeItem(RESTART_PENDING_KEY)
            setRestartPending(null)
          } else {
            setRestartPending(parsed)
          }
        } catch {
          localStorage.removeItem(RESTART_PENDING_KEY)
        }
      } else {
        setRestartPending(null)
      }
    } catch {
      showToast.error('Failed to load Remote MCP state', 'admin')
    } finally {
      setLoading(false)
    }
  }

  const handleSaveSettings = async () => {
    if (!pendingSettings || !settings) return
    if (settingsEqual(pendingSettings, settings)) return
    setSavingSettings(true)
    try {
      const res = await adminApi.updateMCPSettings({
        http_enabled: pendingSettings.http_enabled,
        public_url: pendingSettings.public_url,
        require_approval: pendingSettings.require_approval,
        write_scope_enabled: pendingSettings.write_scope_enabled,
      })
      if (res.status !== 'success') {
        showToast.error(res.message ?? 'Failed to save settings', 'admin')
        return
      }
      // Persist the saved values so we can show the "restart required"
      // banner on reloads until the running process actually picks them up.
      localStorage.setItem(RESTART_PENDING_KEY, JSON.stringify(pendingSettings))
      setRestartPending(pendingSettings)
      showToast.success('Saved. Restart the openalgo service to apply.', 'admin')
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { message?: string } } })?.response?.data?.message ??
        'Failed to save settings'
      showToast.error(msg, 'admin')
    } finally {
      setSavingSettings(false)
    }
  }

  const handleCopyMcpUrl = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url)
      showToast.success('MCP URL copied', 'admin')
    } catch {
      showToast.error('Copy failed — copy manually', 'admin')
    }
  }

  const settingsDirty = !!(settings && pendingSettings && !settingsEqual(settings, pendingSettings))

  const reloadAudit = async () => {
    try {
      const res = await adminApi.getMCPAudit({
        limit: 100,
        tool: auditTool || undefined,
        scope: auditScope === '__all' ? undefined : auditScope,
        outcome: auditOutcome === '__all' ? undefined : auditOutcome,
      })
      setAudit(res.data)
      setAuditTotal(res.total_in_window)
    } catch {
      showToast.error('Failed to refresh audit log', 'admin')
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time initial load on mount; loadAll is recreated each render and adding it would re-run the load on every render
  useEffect(() => {
    loadAll()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleApprove = async (clientId: string) => {
    setBusyClient(clientId)
    try {
      await adminApi.approveOAuthClient(clientId)
      showToast.success('Client approved', 'admin')
      await loadAll()
    } catch {
      showToast.error('Failed to approve client', 'admin')
    } finally {
      setBusyClient(null)
    }
  }

  const handleRevoke = async () => {
    if (!revokeTarget) return
    setBusyClient(revokeTarget.client_id)
    try {
      const res = await adminApi.revokeOAuthClient(revokeTarget.client_id)
      showToast.success(`Revoked client and ${res.tokens_revoked} active tokens`, 'admin')
      setRevokeTarget(null)
      await loadAll()
    } catch {
      showToast.error('Failed to revoke client', 'admin')
    } finally {
      setBusyClient(null)
    }
  }

  const handleKillSwitch = async () => {
    setKillSwitchBusy(true)
    try {
      const res = await adminApi.triggerMCPKillSwitch()
      showToast.success(`Kill switch fired — ${res.tokens_revoked} tokens revoked`, 'admin')
      setKillSwitchOpen(false)
      await loadAll()
    } catch {
      showToast.error('Kill switch failed', 'admin')
    } finally {
      setKillSwitchBusy(false)
    }
  }

  const pending = useMemo(() => clients.filter((c) => !c.approved && !c.revoked_at), [clients])
  const approved = useMemo(() => clients.filter((c) => c.approved && !c.revoked_at), [clients])
  // Each audit row's identity: the call it records, and which of several
  // identical calls it is, counted from the oldest so that newer calls joining
  // the window do not move it. Shown newest first.
  const auditRows = useMemo(() => {
    const seen = new Map<string, number>()
    const rows = audit.map((entry) => {
      const call = [entry.ts, entry.jti, entry.tool, entry.params_hash].join('|')
      const nth = seen.get(call) ?? 0
      seen.set(call, nth + 1)
      return { entry, key: `${call}|${nth}` }
    })
    return rows.reverse()
  }, [audit])
  const revoked = useMemo(() => clients.filter((c) => c.revoked_at), [clients])

  // The first load draws placeholders; later loads keep the page and block it, as the
  // spinner that stood here did.
  const firstLoad = loading && !settings

  const settingsPanel =
    settings && pendingSettings ? (
      <AdminPanel
        title="Remote MCP settings"
        actions={
          <Badge
            variant={mcpEnabled ? 'status-done' : 'status-off'}
            className="bg-raised px-2 py-0.5"
          >
            Currently {mcpEnabled ? 'enabled' : 'disabled'}
          </Badge>
        }
      >
        <PanelNote className="pt-3">
          Toggle Remote MCP on or off and adjust its OAuth posture. Changes are written to
          <code className="mx-1 font-mono">.env</code>; the openalgo service must be restarted
          before they take effect.
        </PanelNote>

        <div className="space-y-4 px-(--card-pad) pt-1 pb-4">
          {/* MCP URL display — only when public URL is configured */}
          {pendingSettings.mcp_url ? (
            <div className="bg-raised rounded-md p-3">
              <div className={cn(MICRO, 'mb-1')}>MCP URL</div>
              <div className="flex items-center gap-2">
                <code className="text-foreground min-w-0 flex-1 font-mono text-sm leading-5 break-all">
                  {pendingSettings.mcp_url}
                </code>
                <Button
                  size="sm"
                  variant="outline"
                  className="max-md:h-11"
                  onClick={() => handleCopyMcpUrl(pendingSettings.mcp_url)}
                >
                  <Copy /> Copy
                </Button>
              </div>
              <div className="text-text-2 mt-2 text-xs leading-4">
                Point your hosted AI client (claude.ai, chatgpt.com) at this URL.
              </div>
            </div>
          ) : null}

          {/* Public URL input — required when enabling */}
          <div className="space-y-1.5">
            <label
              htmlFor="mcp-public-url"
              className="text-foreground text-sm leading-5 font-medium"
            >
              Public HTTPS origin
            </label>
            <Input
              id="mcp-public-url"
              value={pendingSettings.public_url}
              onChange={(e) =>
                setPendingSettings({ ...pendingSettings, public_url: e.target.value.trim() })
              }
              placeholder="https://yourdomain.com"
              className="h-11 font-mono md:h-8"
            />
            <p className="text-text-2 text-xs leading-4">
              Same as your OpenAlgo dashboard URL. Required when MCP is enabled. Used as the JWT
              issuer / audience claim — tokens are scoped to this exact origin.
            </p>
          </div>
        </div>

        {/* Toggles */}
        <div className={cn('divide-grid divide-y border-t border-line', RULE)}>
          <div className="flex items-start justify-between gap-4 px-(--card-pad) py-3">
            <div>
              <div className="text-foreground text-sm leading-5 font-medium">
                Remote MCP enabled
              </div>
              <p className="text-text-2 mt-0.5 text-xs leading-4">
                Master switch for the <code className="font-mono">/mcp</code> and{' '}
                <code className="font-mono">/oauth/*</code> endpoints. Local stdio MCP (Claude
                Desktop / Cursor) is unaffected.
              </p>
            </div>
            <Switch
              checked={pendingSettings.http_enabled}
              onCheckedChange={(v) => setPendingSettings({ ...pendingSettings, http_enabled: v })}
              className="mt-0.5"
            />
          </div>

          <div className="flex items-start justify-between gap-4 px-(--card-pad) py-3">
            <div>
              <div className="text-foreground text-sm leading-5 font-medium">
                Auto-approve hosted clients
              </div>
              <p className="text-text-2 mt-0.5 text-xs leading-4">
                Off by default: each new connector waits below until you approve it, and
                reconnecting one you approved needs no second approval. When on, anyone can register
                a connector that sends the sign-in to their own site, and one click on Approve in a
                link they send you gives them your account.
              </p>
            </div>
            <Switch
              checked={!pendingSettings.require_approval}
              onCheckedChange={(v) =>
                setPendingSettings({ ...pendingSettings, require_approval: !v })
              }
              className="mt-0.5"
            />
          </div>

          <div className="flex items-start justify-between gap-4 px-(--card-pad) py-3">
            <div>
              <div className="text-foreground text-sm leading-5 font-medium">
                Allow order placement (write:orders)
              </div>
              <p className="text-text-2 mt-0.5 text-xs leading-4">
                Off by default: connectors can read quotes, holdings, positions and funds only,
                including ones allowed to trade before. When on, a connector you allowed to place
                orders on its consent screen can place, modify and cancel live orders.
              </p>
            </div>
            <Switch
              checked={pendingSettings.write_scope_enabled}
              onCheckedChange={(v) =>
                setPendingSettings({ ...pendingSettings, write_scope_enabled: v })
              }
              className="mt-0.5"
            />
          </div>
        </div>

        {/* Save button */}
        <div
          className={cn(
            'flex min-h-12 flex-wrap items-center justify-between gap-2 border-t border-line px-(--card-pad) py-2',
            RULE
          )}
        >
          <div className="text-text-2 text-xs leading-4">
            {settingsDirty ? 'Unsaved changes' : 'No pending changes'}
          </div>
          <div className="flex gap-2">
            {settingsDirty ? (
              <Button
                variant="ghost"
                className="h-11 md:h-8"
                onClick={() => setPendingSettings(settings)}
                disabled={savingSettings}
              >
                Discard
              </Button>
            ) : null}
            <Button
              className="h-11 md:h-8"
              onClick={handleSaveSettings}
              disabled={!settingsDirty || savingSettings}
            >
              {savingSettings ? (
                <Loader2 className="animate-spin motion-reduce:animate-none" />
              ) : (
                <Save />
              )}
              Save changes
            </Button>
          </div>
        </div>
      </AdminPanel>
    ) : null

  return (
    <AdminPage title="Remote MCP" aria-busy={loading || undefined} inert={loading || undefined}>
      <AdminBand
        back={<BackToAdmin />}
        actions={
          <>
            <Button variant="outline" className={BAND_BUTTON} onClick={loadAll}>
              <RefreshCw className={cn(loading && 'animate-spin motion-reduce:animate-none')} />
              Refresh
            </Button>
            {mcpEnabled ? (
              <Button
                variant="danger-outline"
                className={BAND_BUTTON}
                onClick={() => setKillSwitchOpen(true)}
                title="Revoke every active refresh token"
              >
                <AlertTriangle /> Kill switch
              </Button>
            ) : null}
          </>
        }
      />

      {firstLoad ? (
        <div
          aria-hidden="true"
          className="grid grid-cols-1 lg:grid-cols-[384px_minmax(0,1fr)] xl:grid-cols-[440px_minmax(0,1fr)]"
        >
          <div
            className={cn(
              'space-y-3 border-b border-line p-3 lg:border-r lg:border-b-0 xl:p-4',
              RULE
            )}
          >
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
          </div>
          <div className="space-y-3 p-3 xl:p-4">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-24 w-full" />
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[384px_minmax(0,1fr)] xl:grid-cols-[440px_minmax(0,1fr)]">
          {/* Settings card (always visible). It comes first in the DOM and on screen at every
              width, as the source has it, so the reading and tab order follow what is drawn. */}
          <div className={cn('min-w-0 border-b border-line lg:border-r lg:border-b-0', RULE)}>
            {settingsPanel}
          </div>

          {/* Clients */}
          <div className={cn('flex min-w-0 flex-col border-b border-line lg:border-b-0', RULE)}>
            {/* Restart-required banner — shown until the running process picks up the saved values */}
            {restartPending ? (
              <div className={cn('border-b border-line p-3 xl:p-4', RULE)}>
                <Alert variant="warning">
                  <AlertTriangle />
                  <AlertTitle>Restart required to apply changes</AlertTitle>
                  <AlertDescription>
                    Settings saved to <code className="font-mono">.env</code>. Run the following on
                    your server to load them:
                    <pre className="bg-canvas text-foreground mt-2 rounded-sm px-3 py-2 font-mono text-xs leading-4">
                      sudo systemctl restart openalgo
                    </pre>
                    <span className="text-text-2 mt-2 block text-xs leading-4">
                      This banner clears automatically once the running service reflects the new
                      values.
                    </span>
                  </AlertDescription>
                </Alert>
              </div>
            ) : null}

            {/* Disabled state — short hint only; the toggle is in the settings card above */}
            {!mcpEnabled ? (
              <div className="p-3 xl:p-4">
                <Alert>
                  <ShieldAlert />
                  <AlertTitle>Remote MCP is currently disabled</AlertTitle>
                  <AlertDescription className="text-text-2">
                    Hosted AI clients can't reach <code className="font-mono">/mcp</code> right now.
                    Enable it from the settings card above, then restart the service. Local stdio
                    MCP (Claude Desktop / Cursor / Windsurf) is unaffected and works regardless.
                  </AlertDescription>
                </Alert>
              </div>
            ) : null}

            {/* The dashboard sections below only make sense when MCP is running */}
            {!mcpEnabled ? null : (
              <>
                {/* Summary */}
                <div className={cn('flex border-b border-line', RULE)}>
                  <Count
                    label="Pending"
                    value={summary.pending}
                    caption="awaiting approval"
                    attention={summary.pending > 0}
                  />
                  <Count label="Approved" value={summary.approved} caption="active clients" />
                  <Count label="Revoked" value={summary.revoked} caption="disabled" />
                </div>

                {/* Pending */}
                <AdminPanel title="Pending approvals" className={cn('border-b border-line', RULE)}>
                  <PanelNote className="border-grid border-b">
                    A connector you add in Claude or ChatGPT waits here. Approve it only if you
                    added it yourself, after checking where it sends the sign-in back to.
                  </PanelNote>
                  <ClientList empty={pending.length === 0 ? 'No clients awaiting approval.' : null}>
                    {pending.map((c) => (
                      <ClientCard
                        key={c.client_id}
                        client={c}
                        busy={busyClient === c.client_id}
                        onApprove={() => handleApprove(c.client_id)}
                        onRevoke={() => setRevokeTarget(c)}
                      />
                    ))}
                  </ClientList>
                </AdminPanel>

                {/* Approved */}
                <AdminPanel title="Approved clients" className={cn('border-b border-line', RULE)}>
                  <PanelNote className="border-grid border-b">
                    Currently authorized to complete OAuth flows and call MCP tools.
                  </PanelNote>
                  <ClientList empty={approved.length === 0 ? 'No approved clients yet.' : null}>
                    {approved.map((c) => (
                      <ClientCard
                        key={c.client_id}
                        client={c}
                        busy={busyClient === c.client_id}
                        onApprove={() => handleApprove(c.client_id)}
                        onRevoke={() => setRevokeTarget(c)}
                      />
                    ))}
                  </ClientList>
                </AdminPanel>

                {/* Revoked (collapsed by default — show count, expand on demand) */}
                {revoked.length > 0 ? (
                  <AdminPanel
                    title={`Revoked clients (${revoked.length})`}
                    className={cn('border-b border-line lg:border-b-0', RULE)}
                  >
                    <PanelNote className="border-grid border-b">
                      Historical record. These cannot complete OAuth.
                    </PanelNote>
                    <div>
                      {revoked.map((c) => (
                        <ClientCard
                          key={c.client_id}
                          client={c}
                          busy={false}
                          onApprove={() => {}}
                          onRevoke={() => {}}
                        />
                      ))}
                    </div>
                  </AdminPanel>
                ) : null}
              </>
            )}
          </div>
        </div>
      )}

      {/* Audit log */}
      {!firstLoad && mcpEnabled ? (
        <AdminPanel
          title="MCP tool call audit"
          meta={`Showing ${audit.length} of ${auditTotal} entries`}
          className={cn('border-y border-line max-lg:border-t-0', RULE)}
        >
          <PanelNote>
            Tail of <code className="font-mono">log/mcp.jsonl</code>. Every tool call by any client
            is recorded with timestamp, jti, scope, and outcome — params themselves are stored as a
            SHA-256 hash.
          </PanelNote>
          <FilterBar
            className={cn('border-t', RULE)}
            actions={
              <Button
                variant="outline"
                size="sm"
                className="max-md:h-11 max-md:w-full"
                onClick={reloadAudit}
              >
                Apply
              </Button>
            }
          >
            <div className="relative w-full md:w-60">
              <Search
                aria-hidden="true"
                className="text-text-3 pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2"
              />
              <Input
                placeholder="Filter by tool name (substring)"
                value={auditTool}
                onChange={(e) => setAuditTool(e.target.value.slice(0, 100))}
                className="h-11 pl-8 md:h-7 md:text-xs"
              />
            </div>
            <div className="flex w-full gap-2 md:w-auto">
              <Select value={auditScope} onValueChange={setAuditScope}>
                <SelectTrigger size="sm" className="flex-1 max-md:h-11! md:w-44 md:flex-none">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {SCOPE_FILTERS.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select value={auditOutcome} onValueChange={setAuditOutcome}>
                <SelectTrigger size="sm" className="flex-1 max-md:h-11! md:w-44 md:flex-none">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {OUTCOME_FILTERS.map((opt) => (
                    <SelectItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </FilterBar>

          {audit.length === 0 ? (
            <p className="text-text-2 px-(--card-pad) py-6 text-center text-sm leading-5">
              No tool calls yet.
            </p>
          ) : (
            <Table className={TABLE_INSET}>
              <TableHeader className="max-md:sr-only">
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-8" />
                  <TableHead className="md:max-xl:hidden">Time</TableHead>
                  <TableHead>Tool</TableHead>
                  <TableHead>Scope</TableHead>
                  <TableHead>Outcome</TableHead>
                  <TableHead className="text-right">Latency</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {auditRows.map(({ entry, key }) => {
                  const isOpen = expandedAudit === key
                  return (
                    <Fragment key={key}>
                      {/* On phones a row is two lines, as the phone board draws it: tool and outcome,
                          then time, scope and latency. Tablets fold the time under the tool. */}
                      <TableRow
                        className="cursor-pointer max-md:grid max-md:grid-cols-[1rem_minmax(0,1fr)_auto_auto] max-md:items-center max-md:gap-x-2 max-md:gap-y-1 max-md:px-3 max-md:py-2 max-md:[&>td]:p-0! md:[&>td]:py-1.5"
                        onClick={() => setExpandedAudit(isOpen ? null : key)}
                      >
                        <TableCell className="text-text-3 max-md:col-start-1 max-md:row-span-2 max-md:row-start-1 max-md:self-start">
                          {isOpen ? (
                            <ChevronDown className="size-4" />
                          ) : (
                            <ChevronRight className="size-4" />
                          )}
                        </TableCell>
                        <TableCell className="text-text-2 font-mono text-xs max-md:col-start-2 max-md:row-start-2 md:max-xl:hidden">
                          {entry.ts}
                        </TableCell>
                        <TableCell className="text-foreground font-mono text-sm max-md:col-span-2 max-md:col-start-2 max-md:row-start-1 max-md:truncate">
                          {entry.tool}
                          <span className="text-text-2 hidden text-xs leading-4 md:max-xl:block">
                            {entry.ts}
                          </span>
                        </TableCell>
                        <TableCell className="max-md:col-start-3 max-md:row-start-2">
                          <Badge variant="outline" className="font-mono">
                            {entry.scope}
                          </Badge>
                        </TableCell>
                        <TableCell className="max-md:col-start-4 max-md:row-start-1 max-md:justify-self-end">
                          <Badge
                            variant={entry.outcome === 'success' ? 'status-done' : 'status-failed'}
                          >
                            {entry.outcome}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono text-sm max-md:col-start-4 max-md:row-start-2">
                          {entry.duration_ms != null ? `${entry.duration_ms} ms` : '--'}
                        </TableCell>
                      </TableRow>
                      {isOpen ? (
                        <TableRow className="bg-raised hover:bg-raised max-md:block">
                          <TableCell
                            colSpan={6}
                            className="text-xs leading-4 whitespace-normal max-md:block"
                          >
                            <div className="grid grid-cols-1 gap-2 py-1 md:grid-cols-3">
                              <ClientFact label="Client:">{entry.client_id ?? '--'}</ClientFact>
                              <ClientFact label="JTI:">{entry.jti ?? '--'}</ClientFact>
                              <ClientFact label="IP:">{entry.request_ip ?? '--'}</ClientFact>
                              <div className="md:col-span-3">
                                <ClientFact label="Params hash:">
                                  {entry.params_hash ?? '--'}
                                </ClientFact>
                              </div>
                            </div>
                          </TableCell>
                        </TableRow>
                      ) : null}
                    </Fragment>
                  )
                })}
              </TableBody>
            </Table>
          )}
        </AdminPanel>
      ) : null}

      {/* Revoke confirmation dialog */}
      <AlertDialog open={!!revokeTarget} onOpenChange={(o) => !o && setRevokeTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <Ban className="text-loss size-4 shrink-0" />
              Revoke {revokeTarget?.client_name}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              This immediately revokes the client and every refresh token it owns. The client will
              be unable to call MCP tools and must complete a fresh OAuth dance to regain access —
              if it's still approved. Active access tokens already issued continue to work until
              they expire (15 minutes max).
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleRevoke}
              className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
            >
              Revoke client
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Kill switch dialog */}
      <AlertDialog open={killSwitchOpen} onOpenChange={setKillSwitchOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertTriangle className="text-loss size-4 shrink-0" />
              Trigger the Remote MCP kill switch?
            </AlertDialogTitle>
            <AlertDialogDescription className="space-y-2">
              <span className="block">
                This revokes <strong className="text-foreground font-semibold">every</strong>{' '}
                refresh token across <strong className="text-foreground font-semibold">all</strong>{' '}
                approved MCP clients in one shot. Use it if you suspect a stolen token, an
                unexpected order, or before disabling Remote MCP entirely.
              </span>
              <span className="block">
                Active access tokens already issued continue to work until they expire — write tools
                have a 15-minute hard cap. Clients are forced through a fresh OAuth dance to regain
                refresh capability.
              </span>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11" disabled={killSwitchBusy}>
              Cancel
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={handleKillSwitch}
              disabled={killSwitchBusy}
              className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
            >
              {killSwitchBusy ? (
                <Loader2 className="animate-spin motion-reduce:animate-none" />
              ) : null}
              Revoke all MCP tokens
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AdminPage>
  )
}

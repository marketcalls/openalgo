// pages/flow/FlowIndex.tsx
// Flow workflow list page

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  Copy,
  Eye,
  EyeOff,
  Loader2,
  MoreVertical,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
  Webhook,
} from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import {
  activateWorkflow,
  createWorkflow,
  deactivateWorkflow,
  deleteWorkflow,
  disableWebhook,
  enableWebhook,
  flowQueryKeys,
  getWebhookInfo,
  importWorkflow,
  listWorkflows,
  regenerateWebhook,
  updateWebhookAuthType,
  type WorkflowExportData,
  type WorkflowListItem,
} from '@/api/flow'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

// Hairlines that turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'

/** Field labels in the dialogs: the micro label look. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px]'
const TOUCH_ICON = 'max-md:size-11'

/**
 * The last run's dot. Running and pending are work in progress, a status the
 * tone map does not know keeps an empty ring rather than a guessed outcome,
 * and a workflow that never ran is off.
 */
function statusTone(status: string | null) {
  switch (status) {
    case 'completed':
      return 'status-done'
    case 'failed':
      return 'status-failed'
    case 'running':
    case 'pending':
      return 'status-working'
    case null:
      return 'status-off'
    default:
      return 'status-unknown'
  }
}

function WorkflowRow({ workflow }: { workflow: WorkflowListItem }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [isWebhookOpen, setIsWebhookOpen] = useState(false)
  const [showSecret, setShowSecret] = useState(false)

  const activateMutation = useMutation({
    mutationFn: () => activateWorkflow(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.workflows() })
      showToast.success('Workflow activated', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const deactivateMutation = useMutation({
    mutationFn: () => deactivateWorkflow(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.workflows() })
      showToast.success('Workflow deactivated', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: () => deleteWorkflow(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.workflows() })
      showToast.success('Workflow deleted', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  // Webhook queries and mutations
  const webhookQuery = useQuery({
    queryKey: flowQueryKeys.webhook(workflow.id),
    queryFn: () => getWebhookInfo(workflow.id),
    enabled: isWebhookOpen,
  })

  const enableWebhookMutation = useMutation({
    mutationFn: () => enableWebhook(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.webhook(workflow.id) })
      showToast.success('Webhook enabled', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const disableWebhookMutation = useMutation({
    mutationFn: () => disableWebhook(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.webhook(workflow.id) })
      showToast.success('Webhook disabled', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const regenerateWebhookMutation = useMutation({
    mutationFn: () => regenerateWebhook(workflow.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.webhook(workflow.id) })
      showToast.success('Webhook URL and secret regenerated', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const updateAuthTypeMutation = useMutation({
    mutationFn: (authType: 'payload' | 'url') => updateWebhookAuthType(workflow.id, authType),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.webhook(workflow.id) })
      showToast.success('Authentication type updated', 'flow')
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const copyToClipboard = (text: string, label: string) => {
    navigator.clipboard.writeText(text)
    showToast.success(`${label} copied to clipboard`, 'clipboard')
  }

  const statusWords = workflow.last_execution_status
    ? `Last: ${workflow.last_execution_status}`
    : 'No executions'

  return (
    <>
      {/* The click target was a bare div: no role, no tab stop, no key handler.
          The actions menu offered a keyboard route to the same page, so this was
          a redundant-affordance gap rather than a dead end - but the row is the
          primary affordance and should carry it. */}
      {/* biome-ignore lint/a11y/useSemanticElements: the row holds its own actions menu button, and an <a> may not contain a button; the row stays a div with the link role, a tab stop and Enter and Space. */}
      <div
        role="link"
        tabIndex={0}
        aria-label={`Open workflow ${workflow.name}`}
        className={cn(
          // Phone: name and menu, then the last run and the date, then the description.
          // From 768 one line of fixed columns, so state and last run line up down the list.
          'group border-grid grid cursor-pointer grid-cols-[8px_minmax(0,1fr)_auto] content-center items-center gap-x-3 border-b px-3 py-3 transition-colors duration-120 ease-out motion-reduce:transition-none',
          'md:min-h-14 md:grid-cols-[8px_minmax(0,1fr)_200px_120px_auto] md:py-2 xl:px-4',
          'hover:bg-raised focus-visible:outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2',
          RULE
        )}
        onClick={() => navigate(`/flow/editor/${workflow.id}`)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            navigate(`/flow/editor/${workflow.id}`)
          }
        }}
      >
        {/* Active is a filled dot and strong text; green is kept for profit. */}
        <span
          aria-hidden="true"
          className={cn(
            'col-start-1 row-start-1 size-2 rounded-full md:row-span-2',
            workflow.is_active ? 'bg-foreground' : 'border-edge border'
          )}
        />
        {/* A name is never cut short: it wraps, breaking a long word if it must. */}
        <div
          className={cn(
            'col-start-2 row-start-1 min-w-0 text-sm leading-5 [overflow-wrap:anywhere]',
            // Without a description the name takes both lines, so it centres on the row.
            !workflow.description && 'md:row-span-2',
            workflow.is_active ? 'text-foreground font-semibold' : 'text-text-2 font-medium'
          )}
        >
          {workflow.name}
        </div>
        {workflow.description && (
          // Two lines below 1024, and one from 1024 where the column is wider; the title
          // carries the full text to a pointer.
          <p
            title={workflow.description}
            className="text-text-2 col-start-2 row-start-3 min-w-0 pt-1 text-xs leading-4 max-lg:line-clamp-2 md:row-start-2 md:pt-0 lg:truncate"
          >
            {workflow.description}
          </p>
        )}
        <Badge
          variant={statusTone(workflow.last_execution_status)}
          className="col-start-2 row-start-2 mt-1 justify-self-start md:col-start-3 md:row-span-2 md:row-start-1 md:mt-0"
        >
          {statusWords}
        </Badge>
        <span className="text-text-3 col-start-2 row-start-2 mt-1 justify-self-end font-mono text-xs leading-4 md:col-start-4 md:row-span-2 md:row-start-1 md:mt-0">
          {new Date(workflow.updated_at).toLocaleDateString()}
        </span>
        <div className="col-start-3 row-start-1 -my-2 self-start max-md:-mr-2 md:col-start-5 md:row-span-2 md:my-0 md:self-center">
          <DropdownMenu>
            <DropdownMenuTrigger asChild onClick={(e) => e.stopPropagation()}>
              <Button
                variant="ghost"
                size="icon-sm"
                className={TOUCH_ICON}
                aria-label="Workflow actions"
              >
                <MoreVertical className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-48">
              <DropdownMenuItem
                className="max-md:min-h-11"
                onClick={(e) => {
                  e.stopPropagation()
                  navigate(`/flow/editor/${workflow.id}`)
                }}
              >
                Edit
              </DropdownMenuItem>
              <DropdownMenuItem
                className="max-md:min-h-11"
                onClick={(e) => {
                  e.stopPropagation()
                  setIsWebhookOpen(true)
                }}
              >
                <Webhook />
                Webhook
              </DropdownMenuItem>
              {workflow.is_active ? (
                <DropdownMenuItem
                  className="max-md:min-h-11"
                  onClick={(e) => {
                    e.stopPropagation()
                    deactivateMutation.mutate()
                  }}
                >
                  <Pause />
                  Deactivate
                </DropdownMenuItem>
              ) : (
                <DropdownMenuItem
                  className="max-md:min-h-11"
                  onClick={(e) => {
                    e.stopPropagation()
                    activateMutation.mutate()
                  }}
                >
                  <Play />
                  Activate
                </DropdownMenuItem>
              )}
              <DropdownMenuSeparator />
              <DropdownMenuItem
                variant="destructive"
                className="max-md:min-h-11"
                onClick={(e) => {
                  e.stopPropagation()
                  deleteMutation.mutate()
                }}
              >
                <Trash2 />
                Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {/* Webhook Settings Dialog */}
      <Dialog open={isWebhookOpen} onOpenChange={setIsWebhookOpen}>
        <DialogContent className="flex max-h-[90dvh] flex-col gap-0 p-0 sm:max-w-[672px]">
          <DialogHeader className="px-5 pt-5 pb-4">
            <DialogTitle className="flex items-center gap-2">
              <Webhook className="size-4" />
              Webhook Settings
            </DialogTitle>
            <DialogDescription>Configure webhook for "{workflow.name}"</DialogDescription>
          </DialogHeader>

          {webhookQuery.isLoading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="text-text-3 size-6 animate-spin" />
            </div>
          ) : webhookQuery.data ? (
            <>
              <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 pb-5">
                {/* Enable/Disable Toggle */}
                <div className="border-line flex items-center justify-between gap-4 rounded-lg border p-4">
                  <div>
                    <Label className="text-base leading-6">Enable Webhook</Label>
                    <p className="text-text-2 text-sm leading-5">
                      Allow external systems to trigger this workflow
                    </p>
                  </div>
                  <Switch
                    checked={webhookQuery.data.webhook_enabled}
                    onCheckedChange={(checked) => {
                      if (checked) {
                        enableWebhookMutation.mutate()
                      } else {
                        disableWebhookMutation.mutate()
                      }
                    }}
                    disabled={enableWebhookMutation.isPending || disableWebhookMutation.isPending}
                  />
                </div>

                {/* Authentication Type */}
                <div className="space-y-2">
                  <Label className={MICRO}>Authentication Method</Label>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <button
                      type="button"
                      className={cn(
                        'rounded-md border p-4 text-left transition-colors duration-120 ease-out motion-reduce:transition-none',
                        'focus-visible:outline-ring focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50',
                        webhookQuery.data.webhook_auth_type === 'payload'
                          ? 'border-brand bg-brand-soft ring-brand ring-1'
                          : 'border-edge hover:bg-raised'
                      )}
                      onClick={() => updateAuthTypeMutation.mutate('payload')}
                      disabled={updateAuthTypeMutation.isPending}
                    >
                      <div className="text-foreground text-sm leading-5 font-medium">
                        Secret in Payload
                      </div>
                      <p className="text-text-2 mt-1 text-xs leading-4">
                        For TradingView, custom scripts
                      </p>
                    </button>
                    <button
                      type="button"
                      className={cn(
                        'rounded-md border p-4 text-left transition-colors duration-120 ease-out motion-reduce:transition-none',
                        'focus-visible:outline-ring focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50',
                        webhookQuery.data.webhook_auth_type === 'url'
                          ? 'border-brand bg-brand-soft ring-brand ring-1'
                          : 'border-edge hover:bg-raised'
                      )}
                      onClick={() => updateAuthTypeMutation.mutate('url')}
                      disabled={updateAuthTypeMutation.isPending}
                    >
                      <div className="text-foreground text-sm leading-5 font-medium">
                        Secret in URL
                      </div>
                      <p className="text-text-2 mt-1 text-xs leading-4">
                        For Chartink, fixed-format services
                      </p>
                    </button>
                  </div>
                </div>

                {/* Webhook URL */}
                <div className="space-y-2">
                  <Label className={MICRO}>Webhook URL</Label>
                  <div className="flex gap-2">
                    <Input
                      readOnly
                      value={webhookQuery.data.webhook_url}
                      className="font-mono max-md:h-11"
                    />
                    <Button
                      variant="outline"
                      size="icon"
                      className={TOUCH_ICON}
                      onClick={() => copyToClipboard(webhookQuery.data.webhook_url, 'URL')}
                      aria-label="Copy webhook URL"
                    >
                      <Copy />
                    </Button>
                  </div>
                </div>

                {/* Webhook URL with Symbol */}
                <div className="space-y-2">
                  <Label className={MICRO}>Webhook URL (with symbol)</Label>
                  <div className="flex gap-2">
                    <Input
                      readOnly
                      value={webhookQuery.data.webhook_url_with_symbol}
                      className="font-mono max-md:h-11"
                    />
                    <Button
                      variant="outline"
                      size="icon"
                      className={TOUCH_ICON}
                      onClick={() =>
                        copyToClipboard(webhookQuery.data.webhook_url_with_symbol, 'URL')
                      }
                      aria-label="Copy webhook URL with symbol"
                    >
                      <Copy />
                    </Button>
                  </div>
                  <p className="text-text-2 text-xs leading-4">
                    Replace {'{symbol}'} with actual symbol like RELIANCE, INFY, etc.
                  </p>
                </div>

                {/* Webhook Secret */}
                <div className="space-y-2">
                  <Label className={MICRO}>Webhook Secret</Label>
                  <div className="flex gap-2">
                    <div className="relative flex-1">
                      <Input
                        readOnly
                        type={showSecret ? 'text' : 'password'}
                        value={webhookQuery.data.webhook_secret}
                        className="pr-10 font-mono max-md:h-11 max-md:pr-12"
                      />
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        className="absolute top-0.5 right-0.5 max-md:top-0 max-md:right-0 max-md:size-11"
                        onClick={() => setShowSecret(!showSecret)}
                        aria-label={showSecret ? 'Hide webhook secret' : 'Show webhook secret'}
                      >
                        {showSecret ? <EyeOff /> : <Eye />}
                      </Button>
                    </div>
                    <Button
                      variant="outline"
                      size="icon"
                      className={TOUCH_ICON}
                      onClick={() => copyToClipboard(webhookQuery.data.webhook_secret, 'Secret')}
                      aria-label="Copy webhook secret"
                    >
                      <Copy />
                    </Button>
                  </div>
                  <p className="text-text-2 text-xs leading-4">
                    {webhookQuery.data.webhook_auth_type === 'url'
                      ? 'Append this secret to URL as ?secret=...'
                      : 'Include this secret in your webhook payload as "secret" field'}
                  </p>
                </div>

                {/* URL with Secret (for URL auth type) */}
                {webhookQuery.data.webhook_auth_type === 'url' &&
                  webhookQuery.data.webhook_url_with_secret && (
                    <div className="space-y-2">
                      <Label className={MICRO}>Webhook URL (with secret)</Label>
                      <div className="flex gap-2">
                        <Input
                          readOnly
                          value={
                            showSecret
                              ? webhookQuery.data.webhook_url_with_secret
                              : `${webhookQuery.data.webhook_url}?secret=........`
                          }
                          className="font-mono max-md:h-11"
                        />
                        <Button
                          variant="outline"
                          size="icon"
                          className={TOUCH_ICON}
                          onClick={() =>
                            copyToClipboard(
                              webhookQuery.data.webhook_url_with_secret!,
                              'URL with secret'
                            )
                          }
                          aria-label="Copy webhook URL with secret"
                        >
                          <Copy />
                        </Button>
                      </div>
                      <p className="text-text-2 text-xs leading-4">
                        Use this URL for Chartink and other services with fixed payloads
                      </p>
                    </div>
                  )}

                {/* Example Usage */}
                <div className="space-y-2">
                  <Label className={MICRO}>Example Usage</Label>
                  <div className="bg-raised rounded-md p-3 xl:p-4">
                    {webhookQuery.data.webhook_auth_type === 'url' ? (
                      <>
                        <p className="text-text-2 mb-2 text-xs leading-4">
                          For Chartink (secret in URL):
                        </p>
                        <pre className="text-foreground overflow-x-auto font-mono text-xs leading-4">
                          {`POST ${webhookQuery.data.webhook_url}?secret=${showSecret ? webhookQuery.data.webhook_secret : '........'}

Chartink payload (sent as-is):
{
  "stocks": "RELIANCE,INFY,TCS",
  "trigger_prices": "2500.50,1800.25,3500.00",
  "triggered_at": "9:30 am",
  "scan_name": "My Scanner",
  "alert_name": "Buy Alert"
}`}
                        </pre>
                      </>
                    ) : (
                      <>
                        <p className="text-text-2 mb-2 text-xs leading-4">
                          For TradingView (secret in payload):
                        </p>
                        <pre className="text-foreground overflow-x-auto font-mono text-xs leading-4">
                          {`POST ${webhookQuery.data.webhook_url}

{
  "secret": "${showSecret ? webhookQuery.data.webhook_secret : '................'}",
  "symbol": "RELIANCE",
  "action": "BUY",
  "quantity": 10,
  "price": 2500.50
}`}
                        </pre>
                      </>
                    )}
                  </div>
                </div>
              </div>

              {/* Regenerate Button: it breaks every alert pointing at the old URL, so it reads as destructive. */}
              <div
                className={cn(
                  'border-line flex justify-end border-t px-5 py-4 max-md:flex-col',
                  RULE
                )}
              >
                <Button
                  variant="danger-outline"
                  className={TOUCH}
                  onClick={() => regenerateWebhookMutation.mutate()}
                  disabled={regenerateWebhookMutation.isPending}
                >
                  {regenerateWebhookMutation.isPending ? (
                    <Loader2 className="animate-spin" />
                  ) : (
                    <RefreshCw />
                  )}
                  Regenerate URL & Secret
                </Button>
              </div>
            </>
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  )
}

export default function FlowIndex() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [isCreateOpen, setIsCreateOpen] = useState(false)
  const [isImportOpen, setIsImportOpen] = useState(false)
  const [newWorkflowName, setNewWorkflowName] = useState('')
  const [importJson, setImportJson] = useState('')
  const [importError, setImportError] = useState<string | null>(null)

  const {
    data: workflows,
    isLoading,
    isError,
    error: listError,
    refetch,
  } = useQuery({
    queryKey: flowQueryKeys.workflows(),
    queryFn: listWorkflows,
  })

  const createMutation = useMutation({
    mutationFn: createWorkflow,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.workflows() })
      setIsCreateOpen(false)
      setNewWorkflowName('')
      navigate(`/flow/editor/${data.id}`)
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const importMutation = useMutation({
    mutationFn: importWorkflow,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: flowQueryKeys.workflows() })
      setIsImportOpen(false)
      setImportJson('')
      setImportError(null)
      showToast.success(`Workflow "${data.name}" imported`, 'flow')
      navigate(`/flow/editor/${data.id}`)
    },
    onError: (error: Error) => {
      showToast.error(error.message, 'flow')
    },
  })

  const handleCreate = () => {
    if (!newWorkflowName.trim()) return
    createMutation.mutate({ name: newWorkflowName.trim() })
  }

  const handleImport = () => {
    setImportError(null)
    try {
      const parsed = JSON.parse(importJson) as WorkflowExportData
      // Validate basic structure
      if (!parsed.name || !Array.isArray(parsed.nodes) || !Array.isArray(parsed.edges)) {
        setImportError('Invalid workflow format. Must have name, nodes, and edges.')
        return
      }
      importMutation.mutate(parsed)
    } catch {
      setImportError('Invalid JSON format. Please check the workflow data.')
    }
  }

  const handleFileUpload = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return

    const reader = new FileReader()
    reader.onload = (e) => {
      const content = e.target?.result as string
      setImportJson(content)
      setImportError(null)
    }
    reader.onerror = () => {
      setImportError('Failed to read file')
    }
    reader.readAsText(file)
  }

  // The page's own description and actions, under its title in the top bar.
  const header = (
    <div
      className={cn(
        'border-line bg-surface flex flex-col gap-3 border-b px-3 py-3 md:min-h-14 md:flex-row md:items-center md:justify-between md:py-2 xl:px-4',
        RULE
      )}
    >
      <div className="min-w-0">
        <h1 className="sr-only">Flow Editor</h1>
        <p className="text-text-2 text-sm leading-5">Create and manage your trading automations</p>
      </div>
      <div className="grid shrink-0 grid-cols-2 gap-2 md:flex md:items-center">
        <Button variant="outline" className={TOUCH} onClick={() => setIsImportOpen(true)}>
          <Upload />
          Import
        </Button>
        <Button className={TOUCH} onClick={() => setIsCreateOpen(true)}>
          <Plus />
          New Workflow
        </Button>
      </div>
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {header}

      {/* The header and both dialogs stay mounted while the list loads, so Import and
          New Workflow open the moment they are clicked. */}
      {isLoading ? (
        <div aria-busy="true">
          {[0, 1, 2, 3].map((row) => (
            <div
              key={row}
              className={cn(
                'border-grid grid min-h-14 grid-cols-[8px_minmax(0,1fr)_auto] items-center gap-x-3 border-b px-3 md:grid-cols-[8px_minmax(0,1fr)_200px_120px_28px] xl:px-4',
                RULE
              )}
            >
              <Skeleton className="size-2 rounded-full" />
              <div className="space-y-2">
                <Skeleton className="h-3 w-48 max-w-full" />
                <Skeleton className="h-2.5 w-80 max-w-full" />
              </div>
              <Skeleton className="hidden h-3 w-24 md:block" />
              <Skeleton className="hidden h-3 w-16 justify-self-end md:block" />
            </div>
          ))}
        </div>
      ) : isError ? (
        // Without this branch a failed fetch left workflows undefined and
        // isLoading false, so an expired session or a 500 rendered the cheerful
        // "No workflows yet" empty state - telling the user their workflows were
        // gone. Retries are capped at 1, so this is two requests away.
        <div className="flex flex-col items-center justify-center px-6 py-24 text-center">
          <AlertCircle className="text-loss size-6" aria-hidden="true" />
          <h3 className="text-foreground pt-3 text-sm leading-5 font-medium">
            Could not load workflows
          </h3>
          <p className="text-text-2 max-w-md pt-1 text-xs leading-4">
            {listError instanceof Error
              ? listError.message
              : 'Something went wrong while loading your workflows.'}
          </p>
          <Button
            variant="secondary"
            size="sm"
            className={cn('mt-4', TOUCH)}
            onClick={() => refetch()}
          >
            Retry
          </Button>
        </div>
      ) : workflows && workflows.length > 0 ? (
        <div>
          {workflows.map((workflow) => (
            <WorkflowRow key={workflow.id} workflow={workflow} />
          ))}
        </div>
      ) : (
        <div className="py-16">
          <EmptyState
            icon={Plus}
            title="No workflows yet"
            description="Create your first workflow to automate your trading"
            action={
              <Button
                variant="secondary"
                size="sm"
                className={cn('md:h-9 md:px-[15px] xl:h-7 xl:px-[9px]', TOUCH)}
                onClick={() => setIsCreateOpen(true)}
              >
                Create Workflow
              </Button>
            }
          />
        </div>
      )}

      <Dialog open={isCreateOpen} onOpenChange={setIsCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create New Workflow</DialogTitle>
            <DialogDescription>Give your workflow a name to get started</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <Label htmlFor="name">Workflow Name</Label>
            <Input
              id="name"
              className="h-9 max-md:h-11"
              placeholder="e.g., Morning Order Automation"
              value={newWorkflowName}
              onChange={(e) => setNewWorkflowName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleCreate()}
              autoFocus
            />
          </div>
          <DialogFooter>
            <Button variant="outline" className={TOUCH} onClick={() => setIsCreateOpen(false)}>
              Cancel
            </Button>
            <Button
              className={TOUCH}
              onClick={handleCreate}
              disabled={!newWorkflowName.trim() || createMutation.isPending}
            >
              {createMutation.isPending && <Loader2 className="animate-spin" />}
              Create
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={isImportOpen}
        onOpenChange={(open) => {
          setIsImportOpen(open)
          if (!open) {
            setImportJson('')
            setImportError(null)
          }
        }}
      >
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Import Workflow</DialogTitle>
            <DialogDescription>
              Import a workflow from a JSON file or paste the JSON data
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="file">Upload File</Label>
              {/* A native file input, so the browser's own file picker opens; only its
                  button is drawn as an outline button. */}
              <Input
                id="file"
                type="file"
                accept=".json"
                onChange={handleFileUpload}
                className={cn(
                  'text-text-2 h-auto cursor-pointer border-0 bg-transparent px-0 py-0 text-sm',
                  'file:border-edge file:text-foreground file:hover:bg-raised file:mr-3 file:h-8 file:cursor-pointer file:rounded-md file:border file:border-solid file:px-[11px] max-md:file:h-11'
                )}
              />
            </div>
            <div className="flex items-center gap-3">
              <span className={cn('border-line h-px flex-1 border-t', RULE)} />
              <span className="text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]">
                or paste JSON
              </span>
              <span className={cn('border-line h-px flex-1 border-t', RULE)} />
            </div>
            <div className="space-y-2">
              <Label htmlFor="json">Workflow JSON</Label>
              <Textarea
                id="json"
                placeholder='{"name": "My Workflow", "nodes": [...], "edges": [...]}'
                value={importJson}
                aria-invalid={importError ? true : undefined}
                onChange={(e) => {
                  setImportJson(e.target.value)
                  setImportError(null)
                }}
                className="h-40 font-mono text-sm"
              />
              {importError && <p className="text-loss text-xs leading-4">{importError}</p>}
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" className={TOUCH} onClick={() => setIsImportOpen(false)}>
              Cancel
            </Button>
            <Button
              className={TOUCH}
              onClick={handleImport}
              disabled={!importJson.trim() || importMutation.isPending}
            >
              {importMutation.isPending && <Loader2 className="animate-spin" />}
              Import
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

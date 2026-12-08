import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useId, useRef, useState } from 'react'
import {
  deleteMcpConnector,
  type McpConnector,
  type McpConnectorCheck,
  type McpConnectorPatch,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
  testMcpConnector,
} from '@/api/agentMcp'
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
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { cn } from '@/lib/utils'
import { ConnectorLogo } from './ConnectorLogo'
import { McpSignInSection, useMcpSignIn } from './McpSignIn'
import { McpReviewedTools, McpToolTrust } from './McpTools'
import { StatusLine } from './SettingsList'
import { connectorNeedsKey, connectorStatus } from './settingsStatus'

function httpsLink(value: string | null): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

function useConnectorActions(connector: McpConnector) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [check, setCheck] = useState<McpConnectorCheck | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })

  const patch = useMutation({
    mutationFn: (body: McpConnectorPatch) => patchMcpConnector(connector.key, body),
    onMutate: () => setError(null),
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not change ${connector.title}. Try again.`)),
    onSettled: () => {
      void refresh()
    },
  })

  const test = useMutation({
    mutationFn: () => testMcpConnector(connector.key),
    onMutate: () => {
      setError(null)
      setCheck(null)
    },
    onSuccess: (results) => {
      setCheck(results.find((result) => result.key === connector.key) ?? null)
      void refresh()
    },
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not test ${connector.title}. Try again.`)),
  })

  return { patch, test, error, check }
}

type Actions = ReturnType<typeof useConnectorActions>

function CheckResult({ check }: { check: McpConnectorCheck }) {
  return (
    <p
      className={cn(
        'rounded-md border px-3 py-2 text-xs',
        check.ok
          ? 'border-emerald-500/50 bg-emerald-50 text-emerald-900 dark:border-emerald-600/60 dark:bg-emerald-950/40 dark:text-emerald-200'
          : 'border-destructive/50 bg-destructive/5 text-destructive'
      )}
    >
      {check.message || (check.ok ? 'The test passed.' : 'The test failed.')}
    </p>
  )
}

function TestButton({ actions }: { actions: Actions }) {
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={actions.test.isPending}
      onClick={() => actions.test.mutate()}
    >
      {actions.test.isPending ? 'Testing' : 'Test'}
    </Button>
  )
}

function Outcome({ actions }: { actions: Actions }) {
  return (
    <>
      {actions.test.isPending ? (
        <p className="text-xs text-muted-foreground">
          A slow server can take up to half a minute to answer.
        </p>
      ) : null}
      {actions.check ? <CheckResult check={actions.check} /> : null}
      {actions.error ? <p className="text-sm text-destructive">{actions.error}</p> : null}
    </>
  )
}

function Unavailable({ connector }: { connector: McpConnector }) {
  if (!connector.enabled || connector.status !== 'unavailable') return null
  return (
    <p className="text-sm text-muted-foreground">
      {connector.status_message ??
        `${connector.title} is not answering right now. The agent carries on without it and tries again later.`}
    </p>
  )
}

function RowShell({
  connector,
  actions,
  switchDisabled,
  switchNote,
  children,
}: {
  connector: McpConnector
  actions: Actions
  switchDisabled: boolean
  switchNote: string | null
  children: ReactNode
}) {
  const headingId = useId()
  const noteId = useId()
  const detailsId = useId()
  const [open, setOpen] = useState(false)
  const pending = actions.patch.isPending ? actions.patch.variables?.enabled : undefined
  const checked = pending ?? connector.enabled
  return (
    <section aria-labelledby={headingId}>
      <div className="flex min-h-16 items-center gap-3 px-4 py-3">
        <ConnectorLogo connector={connector} />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <h3 id={headingId} className="text-sm leading-5 font-normal break-words">
            {connector.title}
          </h3>
          <StatusLine status={connectorStatus(connector)} />
        </div>
        <Switch
          checked={checked}
          disabled={actions.patch.isPending || (switchDisabled && !connector.enabled)}
          onCheckedChange={(next) => actions.patch.mutate({ enabled: next })}
          aria-label={`Use ${connector.title}`}
          aria-describedby={switchNote ? noteId : undefined}
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="shrink-0"
          aria-expanded={open}
          aria-controls={detailsId}
          onClick={() => setOpen(!open)}
        >
          {open ? 'Close' : 'Manage'}
        </Button>
      </div>
      {switchNote && !connector.enabled ? (
        <p id={noteId} className="-mt-1 px-4 pb-3 text-xs text-muted-foreground">
          {switchNote}
        </p>
      ) : null}
      {open ? (
        <div id={detailsId} className="space-y-3 px-4 pt-1 pb-4">
          {children}
        </div>
      ) : null}
      <div className="space-y-2 px-4 empty:hidden [&:not(:empty)]:pb-4">
        <Outcome actions={actions} />
      </div>
    </section>
  )
}

function Disclaimer({ connector }: { connector: McpConnector }) {
  return connector.data_disclaimer ? (
    <p className="text-xs text-muted-foreground">{connector.data_disclaimer}</p>
  ) : null
}

function Description({ connector }: { connector: McpConnector }) {
  return connector.description ? <p className="text-sm">{connector.description}</p> : null
}

export function BuiltinConnectorRow({ connector }: { connector: McpConnector }) {
  const actions = useConnectorActions(connector)
  return (
    <RowShell connector={connector} actions={actions} switchDisabled={false} switchNote={null}>
      <Description connector={connector} />
      <Disclaimer connector={connector} />
      <Unavailable connector={connector} />
      <p className="text-xs text-muted-foreground">
        Part of OpenAlgo: its address and tools are fixed by this release. You can switch it off,
        but not edit or delete it.
      </p>
      <McpReviewedTools tools={connector.tools} />
      <TestButton actions={actions} />
    </RowShell>
  )
}

function ModuleKey({ connector, actions }: { connector: McpConnector; actions: Actions }) {
  const inputId = useId()
  const inputRef = useRef<HTMLInputElement>(null)
  const [typed, setTyped] = useState(false)
  if (connector.auth.type !== 'header') return null
  const auth = connector.auth
  const saved = connector.headers.find(
    (header) => header.name.toLowerCase() === auth.header_name.toLowerCase() && header.set
  )

  const saveKey = () => {
    const field = inputRef.current
    const value = field?.value.trim() ?? ''
    if (!value) return
    if (field) field.value = ''
    setTyped(false)
    actions.patch.mutate({ header_value: value })
  }

  return (
    <div className="space-y-2">
      <Label htmlFor={inputId} className="text-sm font-medium">
        {auth.label}
      </Label>
      {auth.help ? <p className="text-xs text-muted-foreground">{auth.help}</p> : null}
      {saved ? (
        <p className="text-xs text-muted-foreground">
          Saved
          {saved.fingerprint ? (
            <>
              {' '}
              (<span className="font-mono">{saved.fingerprint}</span>)
            </>
          ) : null}
          . OpenAlgo never shows it again. Saving a new one tests the connection first.
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">
          Stored encrypted and never shown again. Saving it tests the connection first.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Input
          ref={inputRef}
          id={inputId}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          placeholder={saved ? 'Leave blank to keep the saved value' : auth.header_name}
          disabled={actions.patch.isPending}
          onChange={(event) => setTyped(event.target.value.trim() !== '')}
          className="min-w-0 flex-1 font-mono text-xs"
        />
        <Button
          type="button"
          size="sm"
          disabled={!typed || actions.patch.isPending}
          onClick={saveKey}
        >
          {saved ? 'Replace' : 'Save'}
        </Button>
        {saved ? (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={actions.patch.isPending}
            onClick={() => actions.patch.mutate({ header_value: null })}
          >
            Remove
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function moduleSwitchNote(connector: McpConnector): string | null {
  if (connector.auth.type === 'header') {
    const auth = connector.auth
    const hasKey = connector.headers.some(
      (header) => header.name.toLowerCase() === auth.header_name.toLowerCase() && header.set
    )
    if (!hasKey) return `Save your ${auth.label} first.`
  }
  if (connector.last_test_ok === false && connector.last_test_message)
    return connector.last_test_message
  return 'Switching it on tests the connection first, and it stays off if the test fails.'
}

export function ModuleConnectorRow({ connector }: { connector: McpConnector }) {
  const actions = useConnectorActions(connector)
  const needsKey = connectorNeedsKey(connector)
  const terms = httpsLink(connector.terms_url)
  const privacy = httpsLink(connector.privacy_url)
  return (
    <RowShell
      connector={connector}
      actions={actions}
      switchDisabled={needsKey}
      switchNote={moduleSwitchNote(connector)}
    >
      {connector.vendor ? (
        <p className="text-xs text-muted-foreground">From {connector.vendor}</p>
      ) : null}
      <Description connector={connector} />
      <Disclaimer connector={connector} />
      {connector.has_logo && connector.logo_notice ? (
        <p className="text-xs text-muted-foreground">{connector.logo_notice}</p>
      ) : null}
      {terms || privacy ? (
        <p className="flex flex-wrap gap-3 text-xs">
          {terms ? (
            <a
              href={terms}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-4"
            >
              Terms of use
            </a>
          ) : null}
          {privacy ? (
            <a
              href={privacy}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-4"
            >
              Privacy policy
            </a>
          ) : null}
        </p>
      ) : null}
      <Unavailable connector={connector} />
      <ModuleKey connector={connector} actions={actions} />
      <McpReviewedTools tools={connector.tools} />
      <TestButton actions={actions} />
    </RowShell>
  )
}

function customSwitchNote(connector: McpConnector): string | null {
  if (connector.test_current) return null
  if (connector.last_test_ok === true)
    return 'Changed since its last test. Test it again before switching it on.'
  if (connector.last_test_ok === false)
    return `${connector.last_test_message ?? 'The last test failed.'} It stays off until a test passes.`
  return 'Saved off until tested. Test it before switching it on.'
}

export function CustomConnectorRow({
  connector,
  onEdit,
}: {
  connector: McpConnector
  onEdit: (connector: McpConnector) => void
}) {
  const queryClient = useQueryClient()
  const actions = useConnectorActions(connector)
  const signIn = useMcpSignIn(connector, () => actions.test.mutate())
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)

  const remove = useMutation({
    mutationFn: () => deleteMcpConnector(connector.key),
    onMutate: () => setDeleteError(null),
    onSuccess: () => {
      setConfirmDelete(false)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setDeleteError(mcpErrorMessage(cause, `OpenAlgo could not delete ${connector.title}.`)),
  })

  const trusted =
    actions.patch.isPending && actions.patch.variables?.trusted_tools
      ? actions.patch.variables.trusted_tools
      : connector.trusted_tools

  return (
    <RowShell
      connector={connector}
      actions={actions}
      switchDisabled={!connector.test_current}
      switchNote={customSwitchNote(connector)}
    >
      <p className="font-mono text-xs break-all text-muted-foreground">{connector.url}</p>
      <Description connector={connector} />
      {connector.headers.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          Sends {connector.headers.map((header) => header.name).join(', ')}, with the values you
          saved.
        </p>
      ) : null}
      <Unavailable connector={connector} />
      <McpSignInSection connector={connector} signIn={signIn} />
      <div className="flex flex-wrap gap-2">
        <TestButton actions={actions} />
        <Button type="button" size="sm" variant="outline" onClick={() => onEdit(connector)}>
          Edit
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            setDeleteError(null)
            setConfirmDelete(true)
          }}
        >
          Delete
        </Button>
      </div>
      {connector.test_current ? (
        <McpToolTrust
          title={connector.title}
          tools={connector.tools}
          trusted={trusted}
          disabled={actions.patch.isPending}
          onChange={(next) => actions.patch.mutate({ trusted_tools: next })}
        />
      ) : null}

      <AlertDialog
        open={confirmDelete}
        onOpenChange={(open) => {
          if (!open) setConfirmDelete(false)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {connector.title}?</AlertDialogTitle>
            <AlertDialogDescription>
              The agent stops using it on the next message, and the header values saved for it are
              deleted with it, as is its sign-in.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {deleteError ? <p className="text-sm text-destructive">{deleteError}</p> : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={remove.isPending}
              onClick={(event) => {
                event.preventDefault()
                remove.mutate()
              }}
            >
              {remove.isPending ? 'Deleting' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </RowShell>
  )
}

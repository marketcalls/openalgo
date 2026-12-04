import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  type EngineCommandShell,
  type EngineModelList,
  type EngineRunAs,
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  getEngines,
  refreshEngines,
} from '@/api/agentEngines'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { CHAT_ENGINES } from '@/lib/agent/engines'
import { CopyButton } from './CopyButton'
import { EngineChatPreview } from './EngineChatPreview'
import { EngineDeviceSignIn } from './EngineDeviceSignIn'
import { EnginePathOverride } from './EnginePathOverride'
import { type EngineRowState, engineRowState } from './engineRowState'

const POLL_MS = 2000

function stateLabel(state: EngineRowState, engine: EngineSnapshot): string {
  switch (state) {
    case 'loading':
      return 'Checking'
    case 'unavailable':
      return 'Not available'
    case 'not_installed':
      return 'Not installed'
    case 'error':
      return engine.needs_update ? 'Needs an update' : 'Needs attention'
    case 'signed_out':
      return 'Signed out'
    case 'cannot_confine':
      return 'Cannot be confined yet'
    case 'ready':
      return 'Ready'
    case 'untested':
      return engine.signed_in === true ? 'Signed in' : 'Installed'
  }
}

function signedInText(engine: EngineSnapshot): string {
  if (engine.signed_in === true) {
    const how = engine.sign_in_method === 'api_key' ? 'Yes, with an API key' : 'Yes'
    return engine.account ? `${how}, as ${engine.account}` : how
  }
  if (engine.signed_in === false) return 'No'
  return 'Unknown'
}

function onApiKey(engine: EngineSnapshot): boolean {
  return engine.signed_in === true && engine.sign_in_method === 'api_key'
}

function ApiKeyNote({ engine }: { engine: EngineSnapshot }) {
  if (!onApiKey(engine)) return null
  const next =
    engine.sign_in_kind === 'device'
      ? ' Choose Sign in again to replace it with a subscription sign-in.'
      : ' Run the sign-in command below to replace it with a subscription sign-in.'
  return (
    <p className="text-sm text-muted-foreground">
      {engine.title} is signed in with an API key, so whatever it runs is billed to that API
      account, not to a subscription.{next}
    </p>
  )
}

function httpsUrl(value: string | null): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

function CommandLine({ command }: { command: string }) {
  return (
    <div className="flex flex-wrap items-start gap-2">
      <code className="block min-w-0 flex-1 rounded-md border border-border bg-muted px-3 py-2 font-mono text-xs break-all">
        {command}
      </code>
      <CopyButton text={command} label="Copy command" />
    </div>
  )
}

interface RescanProps {
  onRescan: () => void
  rescanBusy: boolean
  commandShell: EngineCommandShell
}

type RescanButtonProps = Pick<RescanProps, 'onRescan' | 'rescanBusy'>

function whereToRun(shell: EngineCommandShell): string {
  return shell === 'powershell' ? 'in PowerShell' : 'in a terminal'
}

function CheckAgain({ onRescan, rescanBusy }: RescanButtonProps) {
  return (
    <Button type="button" size="sm" variant="outline" disabled={rescanBusy} onClick={onRescan}>
      {rescanBusy ? 'Checking' : 'Check again'}
    </Button>
  )
}

function InstallHelp({ engine }: { engine: EngineSnapshot }) {
  const docs = httpsUrl(engine.docs_url)
  return (
    <>
      {engine.install_command ? <CommandLine command={engine.install_command} /> : null}
      {docs ? (
        <p className="text-xs">
          <a
            href={docs}
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-4"
          >
            {engine.title} install instructions
          </a>
        </p>
      ) : null}
    </>
  )
}

function Facts({ engine }: { engine: EngineSnapshot }) {
  return (
    <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
      <div className="min-w-0">
        <dt className="text-xs text-muted-foreground">Version</dt>
        <dd className="text-xs">{engine.version ?? 'Unknown'}</dd>
      </div>
      <div className="min-w-0">
        <dt className="text-xs text-muted-foreground">
          {engine.cli_path ? 'Program (your setting)' : 'Program'}
        </dt>
        <dd className="font-mono text-xs break-all">{engine.path ?? 'Unknown'}</dd>
      </div>
      <div className="min-w-0">
        <dt className="text-xs text-muted-foreground">Signed in</dt>
        <dd className="text-xs break-all">{signedInText(engine)}</dd>
      </div>
    </dl>
  )
}

function modelSourceText(engine: EngineSnapshot, models: EngineModelList): string {
  if (models.source === 'cli') {
    return `As ${engine.title} listed them for the account it is signed in to.`
  }
  return `OpenAlgo's list: ${engine.title} has no command that lists its models, so your account may not offer every one.`
}

function EngineModels({ engine }: { engine: EngineSnapshot }) {
  const labelId = useId()
  const models = engine.models
  if (!models && !engine.models_note) return null
  return (
    <div className="space-y-1.5">
      <p id={labelId} className="text-xs text-muted-foreground">
        Models
      </p>
      {models ? (
        <>
          <ul aria-labelledby={labelId} className="flex flex-wrap gap-1.5">
            {models.options.map((model) => (
              <li key={model.id}>
                <Badge variant="outline" title={model.id}>
                  {model.id === models.default ? `${model.label} (default)` : model.label}
                </Badge>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">{modelSourceText(engine, models)}</p>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">{engine.models_note}</p>
      )}
    </div>
  )
}

function TerminalSignIn({
  engine,
  onRescan,
  rescanBusy,
  commandShell,
}: { engine: EngineSnapshot } & RescanProps) {
  if ((engine.signed_in === true && !onApiKey(engine)) || !engine.sign_in_command) return null
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Sign in to {engine.title} yourself, {whereToRun(commandShell)} on the machine running
        OpenAlgo, then check again. OpenAlgo never signs in to {engine.title} for you.
      </p>
      <CommandLine command={engine.sign_in_command} />
      <CheckAgain onRescan={onRescan} rescanBusy={rescanBusy} />
    </div>
  )
}

function badgeVariant(state: EngineRowState, engine: EngineSnapshot) {
  if (state === 'error') return 'destructive'
  const signedInRow = state === 'untested' || state === 'cannot_confine' || state === 'ready'
  return signedInRow && engine.signed_in === true ? 'secondary' : 'outline'
}

function Reason({ text }: { text: string | undefined }) {
  return text ? <p className="text-sm text-muted-foreground">{text}</p> : null
}

function NotInstalled({
  engine,
  onRescan,
  rescanBusy,
  commandShell,
}: { engine: EngineSnapshot } & RescanProps) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        {engine.title} is not installed on the machine running OpenAlgo, and OpenAlgo never installs
        it for you. Run the vendor's command {whereToRun(commandShell)} on that machine, then check
        again.
      </p>
      <InstallHelp engine={engine} />
      <CheckAgain onRescan={onRescan} rescanBusy={rescanBusy} />
    </div>
  )
}

function NeedsAttention({
  engine,
  onRescan,
  rescanBusy,
}: { engine: EngineSnapshot } & RescanButtonProps) {
  const fallback = engine.needs_update
    ? `Update ${engine.title} on the machine running OpenAlgo.`
    : `${engine.title} was found but did not answer when asked for its version.`
  return (
    <div className="space-y-2">
      <p className="text-sm text-destructive">{engine.reason?.trim() || fallback}</p>
      {engine.needs_update ? <InstallHelp engine={engine} /> : null}
      <CheckAgain onRescan={onRescan} rescanBusy={rescanBusy} />
    </div>
  )
}

function ConfinementNote({ state, title }: { state: EngineRowState; title: string }) {
  if (state === 'cannot_confine') {
    return (
      <p className="text-sm text-muted-foreground">
        OpenAlgo cannot yet keep {title}'s own file and shell tools switched off, so it cannot be
        turned on for chats.
      </p>
    )
  }
  if (state === 'untested') {
    return (
      <p className="text-xs text-muted-foreground">
        {title} cannot be used for chats yet. OpenAlgo first has to check that its own file and
        shell tools stay switched off, and that check arrives in a later update.
      </p>
    )
  }
  return null
}

/**
 * Whether the row offers the chat switch: a usable engine whose chats this
 * release serves, while this server allows the preview, or one already on,
 * whatever its state, so it can be switched off.
 */
function offersChats(preview: boolean, state: EngineRowState, engine: EngineSnapshot): boolean {
  const usable = state === 'untested' || state === 'ready'
  return preview && (engine.enabled || (usable && CHAT_ENGINES.has(engine.kind)))
}

interface RowProps extends RescanProps {
  engine: EngineSnapshot
  preview: boolean
}

function RowBody({
  state,
  engine,
  preview,
  onRescan,
  rescanBusy,
  commandShell,
}: { state: EngineRowState } & RowProps) {
  const chats = offersChats(preview, state, engine)
  switch (state) {
    case 'loading':
      return (
        <>
          <p className="text-sm text-muted-foreground">
            Checking whether {engine.title} is installed on the machine running OpenAlgo.
          </p>
          {chats ? <EngineChatPreview engine={engine} /> : null}
        </>
      )
    case 'unavailable':
      return (
        <>
          <p className="text-sm text-muted-foreground">
            {engine.unavailable_reason?.trim() ||
              `${engine.title} is not available on this server.`}
          </p>
          {chats ? <EngineChatPreview engine={engine} /> : null}
        </>
      )
    case 'not_installed':
      return (
        <>
          <NotInstalled
            engine={engine}
            onRescan={onRescan}
            rescanBusy={rescanBusy}
            commandShell={commandShell}
          />
          <Reason text={engine.reason?.trim()} />
          {chats ? <EngineChatPreview engine={engine} /> : null}
          <EnginePathOverride engine={engine} />
        </>
      )
    case 'error':
      return (
        <>
          <Facts engine={engine} />
          <EngineModels engine={engine} />
          <NeedsAttention engine={engine} onRescan={onRescan} rescanBusy={rescanBusy} />
          {chats ? <EngineChatPreview engine={engine} /> : null}
          <EnginePathOverride engine={engine} />
        </>
      )
    default:
      return (
        <>
          <Facts engine={engine} />
          <EngineModels engine={engine} />
          <Reason text={engine.reason?.trim()} />
          <ApiKeyNote engine={engine} />
          {engine.sign_in_kind === 'device' ? (
            <EngineDeviceSignIn engine={engine} />
          ) : (
            <TerminalSignIn
              engine={engine}
              onRescan={onRescan}
              rescanBusy={rescanBusy}
              commandShell={commandShell}
            />
          )}
          {chats && state === 'untested' ? null : (
            <ConfinementNote state={state} title={engine.title} />
          )}
          {chats ? <EngineChatPreview engine={engine} /> : null}
          <EnginePathOverride engine={engine} />
        </>
      )
  }
}

function EngineRow({ engine, preview, onRescan, rescanBusy, commandShell }: RowProps) {
  const headingId = useId()
  const state = engineRowState(engine)

  return (
    <section aria-labelledby={headingId} className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-sm font-semibold">
          {engine.title}
        </h3>
        <Badge variant={badgeVariant(state, engine)}>{stateLabel(state, engine)}</Badge>
      </div>
      <RowBody
        state={state}
        engine={engine}
        preview={preview}
        onRescan={onRescan}
        rescanBusy={rescanBusy}
        commandShell={commandShell}
      />
    </section>
  )
}

function RunAsNote({ runAs }: { runAs: EngineRunAs }) {
  return (
    <p className="text-sm text-muted-foreground">
      OpenAlgo runs as the user <span className="font-mono">{runAs.user}</span> on this machine,
      with its home folder at <span className="font-mono break-all">{runAs.home}</span>. The
      commands below install and sign in each program for that user, so run them exactly as shown.
    </p>
  )
}

export function EnginesPanel() {
  const queryClient = useQueryClient()
  const [rescanError, setRescanError] = useState<string | null>(null)

  const listing = useQuery({
    queryKey: engineQueryKeys.list(),
    queryFn: getEngines,
    retry: false,
    refetchInterval: (query) => (query.state.data?.refreshing ? POLL_MS : false),
  })

  const rescan = useMutation({
    mutationFn: refreshEngines,
    onMutate: () => setRescanError(null),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
    onError: (cause) =>
      setRescanError(engineErrorMessage(cause, 'OpenAlgo could not start a new check.')),
  })

  const data = listing.data
  const refreshing = data?.refreshing === true
  const rescanBusy = rescan.isPending || refreshing
  const onRescan = () => rescan.mutate()
  const engines = data?.engines ?? []

  return (
    <section aria-labelledby="agent-engines-heading" className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="agent-engines-heading" className="text-base font-semibold">
            Engines
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Coding-agent programs installed on the machine running OpenAlgo. OpenAlgo finds each
            one, asks it whether it is signed in, and shows the vendor's own install and sign-in
            commands. It never installs a program and never reads a program's sign-in files. An
            engine keeps its own history of every chat it runs, in its program's own folder on that
            machine.
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={rescanBusy || listing.isLoading}
          onClick={onRescan}
        >
          {rescanBusy ? 'Checking' : 'Rescan'}
        </Button>
      </div>

      {data?.run_as ? <RunAsNote runAs={data.run_as} /> : null}

      {listing.isLoading || (engines.length === 0 && refreshing) ? (
        <div className="space-y-2" aria-busy="true">
          <span className="sr-only">Looking for engines on the machine running OpenAlgo</span>
          <Skeleton className="h-4 w-64" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : null}

      {listing.isError ? (
        <Alert variant="destructive">
          <AlertDescription className="space-y-2">
            <p>{engineErrorMessage(listing.error, 'OpenAlgo could not list the engines.')}</p>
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
          </AlertDescription>
        </Alert>
      ) : null}

      {data && engines.length === 0 && !refreshing ? (
        <p className="text-sm text-muted-foreground">This server lists no engines.</p>
      ) : null}

      {engines.length > 0 ? (
        <div className="divide-y divide-border rounded-lg border border-border">
          {engines.map((engine) => (
            <EngineRow
              key={engine.kind}
              engine={engine}
              preview={data?.preview === true}
              onRescan={onRescan}
              rescanBusy={rescanBusy}
              commandShell={data?.command_shell ?? 'sh'}
            />
          ))}
        </div>
      ) : null}

      {rescanError ? (
        <Alert variant="destructive">
          <AlertDescription>{rescanError}</AlertDescription>
        </Alert>
      ) : null}
    </section>
  )
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useId, useState } from 'react'
import {
  type EngineCommandShell,
  type EngineDocker,
  type EngineKind,
  type EngineModelList,
  type EngineOwnCopy,
  type EngineRunAs,
  type EngineSetUpStep,
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  getEngines,
  installEngine,
  refreshEngines,
  removeEngine,
  setUpEngine,
  signOutEngine,
} from '@/api/agentEngines'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { CopyButton } from './CopyButton'
import { EngineChats } from './EngineChats'
import { EngineDeviceSignIn } from './EngineDeviceSignIn'
import { EngineKeys } from './EngineKeys'
import { EnginePathOverride } from './EnginePathOverride'
import { EngineSetUpSteps } from './EngineSetUpSteps'
import { storeSnapshot } from './engineListing'
import { type EngineRowState, engineRowState } from './engineRowState'
import { downloaded, megabytes, whyNotRunning } from './engineSetUp'
import { SafetyCheckNote } from './SafetyCheckNote'
import { SettingsFold, SettingsItem } from './SettingsList'
import { engineStatus } from './settingsStatus'

const INSTALL_POLL_MS = 1500
const TEST_POLL_MS = 5_000

function signedInText(engine: EngineSnapshot): string {
  if (onFreeModels(engine)) {
    return `No sign-in stored: ${engine.title}'s free models only`
  }
  if (engine.signed_in === true) {
    const how = engine.sign_in_method === 'api_key' ? 'Yes, with an API key' : 'Yes'
    return engine.account ? `${how}, as ${engine.account}` : how
  }
  if (engine.signed_in === false) return 'No'
  return 'Unknown'
}

function startsSignIn(engine: EngineSnapshot): boolean {
  return (
    engine.sign_in_kind === 'device' ||
    engine.sign_in_kind === 'pasted_code' ||
    engine.sign_in_kind === 'browser'
  )
}

function onApiKey(engine: EngineSnapshot): boolean {
  return engine.signed_in === true && engine.sign_in_method === 'api_key'
}

function onFreeModels(engine: EngineSnapshot): boolean {
  return engine.signed_in === true && engine.sign_in_method === 'free'
}

function ApiKeyNote({ engine }: { engine: EngineSnapshot }) {
  if (!onApiKey(engine)) return null
  const next = startsSignIn(engine)
    ? ' Choose Sign in again under Details to replace it with a subscription sign-in.'
    : ' Run the sign-in command under Details to replace it with a subscription sign-in.'
  return (
    <p className="text-sm text-muted-foreground">
      {engine.title} is signed in with an API key, so whatever it runs is billed to that API
      account, not to a subscription.{next}
    </p>
  )
}

function FreeModelsNote({ engine }: { engine: EngineSnapshot }) {
  if (!onFreeModels(engine)) return null
  return (
    <p className="text-sm text-muted-foreground">
      {engine.title} has no sign-in stored, so it runs only its free models, which have a usage
      limit. Run the sign-in command under Details to use a provider you have an account with.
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

function EngineCommand({ engine, command }: { engine: EngineSnapshot; command: string }) {
  const forms = engine.command_prompt_forms
  const prompt = Object.hasOwn(forms, command) ? forms[command] : undefined
  if (!prompt) return <CommandLine command={command} />
  return (
    <div className="space-y-1.5">
      <p className="text-xs text-muted-foreground">In PowerShell:</p>
      <CommandLine command={command} />
      <p className="text-xs text-muted-foreground">In Command Prompt:</p>
      <CommandLine command={prompt} />
    </div>
  )
}

interface RescanProps {
  /** Look again; naming the engine once the trader has just signed in to it in a terminal. */
  onRescan: (signedIn?: EngineKind) => void
  rescanBusy: boolean
  commandShell: EngineCommandShell
}

type RescanButtonProps = Pick<RescanProps, 'onRescan' | 'rescanBusy'>

/** PowerShell alone for a command written only for it: its call operator form
 * with no Command Prompt form beside it. */
function whereToRun(
  shell: EngineCommandShell,
  engine: EngineSnapshot,
  command: string | null | undefined
): string {
  if (shell !== 'powershell') return 'in a terminal'
  const onlyPowerShell =
    command?.startsWith('& ') === true && !Object.hasOwn(engine.command_prompt_forms, command)
  return onlyPowerShell ? 'in PowerShell' : 'in PowerShell or Command Prompt'
}

function CheckAgain({ onRescan, rescanBusy }: RescanButtonProps) {
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={rescanBusy}
      onClick={() => onRescan()}
    >
      {rescanBusy ? 'Checking' : 'Check again'}
    </Button>
  )
}

function InstallHelp({ engine }: { engine: EngineSnapshot }) {
  const docs = httpsUrl(engine.docs_url)
  return (
    <>
      {engine.install_command ? (
        <EngineCommand engine={engine} command={engine.install_command} />
      ) : null}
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

/** How often to read the listing while something runs whose pushed end a dropped socket could lose. */
function pollMs(engines: EngineSnapshot[]): number | false {
  if (
    engines.some(
      (engine) => engine.own_copy?.state === 'installing' || engine.own_copy?.state === 'removing'
    )
  )
    return INSTALL_POLL_MS
  if (engines.some((engine) => engine.testing || engine.test_waiting)) return TEST_POLL_MS
  if (engines.some((engine) => engine.signing_in || engine.checking)) return TEST_POLL_MS
  return false
}

/** Look again for an engine whose install or terminal sign-in the trader has just done. */
function seenToHere(engine: EngineSnapshot, onRescan: RescanProps['onRescan']) {
  const waited = !engine.installed || engine.signed_in === false
  return () => onRescan(waited ? engine.kind : undefined)
}

function PerProviderSignIn({
  engine,
  signIn,
  onRescan,
  rescanBusy,
  commandShell,
}: { engine: EngineSnapshot; signIn: string } & RescanProps) {
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        {engine.title} keeps a sign-in for each provider. To add one or replace a key, run this{' '}
        {whereToRun(commandShell, engine, signIn)} on the machine running OpenAlgo, then check
        again. OpenAlgo never signs in to {engine.title} for you.
      </p>
      <EngineCommand engine={engine} command={signIn} />
      {engine.signed_in === false ? <SafetyCheckNote engine={engine} /> : null}
      {engine.sign_out_command && engine.sign_in_method !== 'free' ? (
        <>
          <p className="text-sm text-muted-foreground">
            To remove one, run this {whereToRun(commandShell, engine, engine.sign_out_command)} and
            choose it:
          </p>
          <EngineCommand engine={engine} command={engine.sign_out_command} />
        </>
      ) : null}
      <CheckAgain onRescan={seenToHere(engine, onRescan)} rescanBusy={rescanBusy} />
    </div>
  )
}

function TerminalSignIn({
  engine,
  onRescan,
  rescanBusy,
  commandShell,
}: { engine: EngineSnapshot } & RescanProps) {
  if (engine.sign_in_per_provider && engine.sign_in_command) {
    return (
      <PerProviderSignIn
        engine={engine}
        signIn={engine.sign_in_command}
        onRescan={onRescan}
        rescanBusy={rescanBusy}
        commandShell={commandShell}
      />
    )
  }
  const another = onApiKey(engine) || onFreeModels(engine)
  if ((engine.signed_in === true && !another) || !engine.sign_in_command) return null
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Sign in to {engine.title} yourself,{' '}
        {whereToRun(commandShell, engine, engine.sign_in_command)} on the machine running OpenAlgo,
        then check again. OpenAlgo never signs in to {engine.title} for you.
      </p>
      <EngineCommand engine={engine} command={engine.sign_in_command} />
      {engine.signed_in === false ? <SafetyCheckNote engine={engine} /> : null}
      <CheckAgain onRescan={seenToHere(engine, onRescan)} rescanBusy={rescanBusy} />
    </div>
  )
}

function OwnSignInNote({ engine }: { engine: EngineSnapshot }) {
  if (!engine.signs_in_own_home) return null
  const { title } = engine
  if (engine.sign_in_per_provider) {
    return (
      <p className="text-sm text-muted-foreground">
        OpenAlgo's sign-ins to {title} are its own, apart from your own {title}: it has none until
        you add one with the command below, even where {title} is signed in on the machine running
        OpenAlgo. Signing in or out with these commands never changes your own.
      </p>
    )
  }
  if (engine.signed_in === true) return null
  return (
    <p className="text-sm text-muted-foreground">
      OpenAlgo's sign-in to {title} is its own, apart from your own {title}: it reads Not signed in
      until you sign in here once, even where {title} is signed in on the machine running OpenAlgo,
      and signing in or out here never changes your own.
    </p>
  )
}

function Reason({ text }: { text: string | undefined }) {
  return text ? <p className="text-sm text-muted-foreground">{text}</p> : null
}

function OwnCopy({ engine, copy }: { engine: EngineSnapshot; copy: EngineOwnCopy }) {
  const queryClient = useQueryClient()
  const install = useMutation({
    mutationFn: () => installEngine(engine.kind),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
  })
  const name = `${engine.title} ${copy.version}`
  if (copy.state === 'installing') {
    return (
      <output className="block text-sm text-muted-foreground">{downloaded(engine, copy)}.</output>
    )
  }
  const failed = install.error
    ? engineErrorMessage(install.error, `OpenAlgo could not install ${engine.title}.`)
    : copy.state === 'failed'
      ? copy.reason
      : null
  if (copy.state === 'installed') {
    return (
      <div className="space-y-2">
        {failed ? <p className="text-sm text-loss">{failed}</p> : null}
        <Button
          type="button"
          size="sm"
          disabled={install.isPending}
          onClick={() => install.mutate()}
        >
          Install {name}
        </Button>
      </div>
    )
  }
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Or let OpenAlgo install {name} for its own use ({megabytes(copy.bytes)} MB), checked against
        the release OpenAlgo was tested on.
        {copy.only_own ? null : ' A copy you install yourself always comes first.'}
      </p>
      {failed ? <p className="text-sm text-loss">{failed}</p> : null}
      <Button type="button" size="sm" disabled={install.isPending} onClick={() => install.mutate()}>
        {copy.state === 'failed' ? `Try installing ${name} again` : `Install ${name}`}
      </Button>
    </div>
  )
}

function RemoveOwnCopy({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const remove = useMutation({
    mutationFn: () => removeEngine(engine.kind),
    onSettled: () => {
      setAsking(false)
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
  })
  const copy = engine.own_copy
  if (!copy?.only_own || !(engine.installed === true || copy.left)) return null
  if (copy.state === 'removing') {
    return <output className="block text-sm text-muted-foreground">Removing {engine.title}.</output>
  }
  const failed = remove.error
    ? engineErrorMessage(remove.error, `OpenAlgo could not remove ${engine.title}.`)
    : copy.state === 'failed'
      ? copy.reason
      : null
  return (
    <div className="space-y-2">
      {failed ? <p className="text-sm text-loss">{failed}</p> : null}
      {copy.state === 'kept' ? <Reason text={copy.reason ?? undefined} /> : null}
      {asking ? (
        <>
          <p className="text-sm text-muted-foreground">
            This deletes {engine.title} from this machine, and with it the working folders of all
            this install's {engine.title} chats and everything it kept for them, so those chats
            start afresh in {engine.title}. The chats themselves stay in OpenAlgo, and so does your
            sign-in. Another OpenAlgo install on this computer keeps its own chats, and the program
            stays while it uses it. A chat that is answering must finish first.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              variant="destructive"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
            >
              {remove.isPending ? 'Removing' : `Remove ${engine.title}`}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setAsking(false)}>
              Keep it
            </Button>
          </div>
        </>
      ) : (
        <Button type="button" size="sm" variant="outline" onClick={() => setAsking(true)}>
          Remove {engine.title}
        </Button>
      )}
    </div>
  )
}

function HeldSignOut({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const signOut = useMutation({
    mutationFn: () => signOutEngine(engine.kind),
    onSettled: () => {
      setAsking(false)
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
  })
  if (!engine.holds_sign_in) return null
  const account = engine.sign_in_account ?? engine.title
  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        OpenAlgo still holds your {account} sign-in for {engine.title}.
      </p>
      {signOut.error ? (
        <p className="text-sm text-loss">
          {engineErrorMessage(signOut.error, `OpenAlgo could not sign ${engine.title} out.`)}
        </p>
      ) : null}
      {asking ? (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="destructive"
            disabled={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            {signOut.isPending ? 'Signing out' : 'Delete the sign-in'}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setAsking(false)}>
            Keep it
          </Button>
        </div>
      ) : (
        <Button type="button" size="sm" variant="ghost" onClick={() => setAsking(true)}>
          Sign out
        </Button>
      )}
    </div>
  )
}

function NotInstalled({
  engine,
  onRescan,
  rescanBusy,
  commandShell,
}: { engine: EngineSnapshot } & RescanProps) {
  if (engine.own_copy?.state === 'installing') {
    return <OwnCopy engine={engine} copy={engine.own_copy} />
  }
  if (engine.checking) {
    return (
      <output className="block text-sm text-muted-foreground">
        {engine.own_copy?.state === 'installed'
          ? `OpenAlgo installed ${engine.title} and is checking it.`
          : `OpenAlgo is looking for ${engine.title} on this machine before it downloads it.`}
      </output>
    )
  }
  const why = whyNotRunning(engine)
  if (why) {
    return (
      <div className="space-y-2">
        <p role="alert" className="text-sm break-words text-loss">
          {why}
        </p>
        {engine.cli_path === null ? (
          <>
            <p className="text-sm text-muted-foreground">
              Run the vendor's command {whereToRun(commandShell, engine, engine.install_command)} on
              the machine running OpenAlgo, then check again.
            </p>
            <InstallHelp engine={engine} />
            {engine.own_copy ? <OwnCopy engine={engine} copy={engine.own_copy} /> : null}
          </>
        ) : null}
        <CheckAgain onRescan={onRescan} rescanBusy={rescanBusy} />
      </div>
    )
  }
  return (
    <div className="space-y-2">
      {engine.install_command || !engine.own_copy ? (
        <p className="text-sm text-muted-foreground">
          {engine.title} is not installed on the machine running OpenAlgo.
          {engine.own_copy ? '' : ' OpenAlgo never installs it for you.'} Run the vendor's command{' '}
          {whereToRun(commandShell, engine, engine.install_command)} on that machine, then check
          again.
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">
          {engine.title} is not installed for OpenAlgo yet. Only OpenAlgo installs it, for its own
          use, from the release it was tested on.
        </p>
      )}
      <InstallHelp engine={engine} />
      {engine.own_copy ? <OwnCopy engine={engine} copy={engine.own_copy} /> : null}
      <HeldSignOut engine={engine} />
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
      <p className="text-sm text-loss">{engine.reason?.trim() || fallback}</p>
      {engine.needs_update ? <InstallHelp engine={engine} /> : null}
      <CheckAgain onRescan={onRescan} rescanBusy={rescanBusy} />
    </div>
  )
}

/** What a row needs rarely: closed until it is asked for. */
function Details({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="-mx-3 -mb-4 border-t border-border md:-mx-4">
      <SettingsFold title="Details" open={open} onToggle={() => setOpen(!open)}>
        <div className="space-y-4 px-3 pt-1 pb-4 md:px-4">{children}</div>
      </SettingsFold>
    </div>
  )
}

function SignIn({ engine, ...rescan }: { engine: EngineSnapshot } & RescanProps) {
  return (
    <>
      <OwnSignInNote engine={engine} />
      {startsSignIn(engine) ? (
        <EngineDeviceSignIn engine={engine} />
      ) : (
        <TerminalSignIn engine={engine} {...rescan} />
      )}
      <EngineKeys engine={engine} />
    </>
  )
}

interface RowProps extends RescanProps {
  engine: EngineSnapshot
}

function RowBody({
  state,
  engine,
  onRescan,
  rescanBusy,
  commandShell,
}: { state: EngineRowState } & RowProps) {
  switch (state) {
    case 'loading':
      return (
        <>
          <p className="text-sm text-muted-foreground">
            Checking whether {engine.title} is installed on the machine running OpenAlgo.
          </p>
          <EngineChats engine={engine} state={state} />
        </>
      )
    case 'unavailable':
      return (
        <>
          <p className="text-sm text-muted-foreground">
            {engine.unavailable_reason?.trim() ||
              `${engine.title} is not available on this server.`}
          </p>
          <EngineChats engine={engine} state={state} />
        </>
      )
    case 'not_installed':
      return (
        <>
          <EngineSetUpSteps engine={engine} />
          <NotInstalled
            engine={engine}
            onRescan={seenToHere(engine, onRescan)}
            rescanBusy={rescanBusy}
            commandShell={commandShell}
          />
          {whyNotRunning(engine) ? null : <Reason text={engine.reason?.trim()} />}
          <EngineChats engine={engine} state={state} />
          <Details>
            <EnginePathOverride engine={engine} />
            <RemoveOwnCopy engine={engine} />
          </Details>
        </>
      )
    case 'error':
      return (
        <>
          <NeedsAttention engine={engine} onRescan={onRescan} rescanBusy={rescanBusy} />
          <EngineChats engine={engine} state={state} />
          <Details>
            <Facts engine={engine} />
            <EngineModels engine={engine} />
            <EnginePathOverride engine={engine} />
            <RemoveOwnCopy engine={engine} />
          </Details>
        </>
      )
    default: {
      const signIn = (
        <SignIn
          engine={engine}
          onRescan={onRescan}
          rescanBusy={rescanBusy}
          commandShell={commandShell}
        />
      )
      const signedIn = engine.signed_in === true
      return (
        <>
          <EngineSetUpSteps engine={engine} />
          <Reason text={engine.reason?.trim()} />
          <ApiKeyNote engine={engine} />
          <FreeModelsNote engine={engine} />
          {signedIn ? null : signIn}
          <EngineChats engine={engine} state={state} />
          <Details>
            <Facts engine={engine} />
            <EngineModels engine={engine} />
            {signedIn ? signIn : null}
            <EnginePathOverride engine={engine} />
            <RemoveOwnCopy engine={engine} />
          </Details>
        </>
      )
    }
  }
}

function RunAsNote({ runAs }: { runAs: EngineRunAs }) {
  return (
    <p className="text-sm text-muted-foreground">
      OpenAlgo runs as the user <span className="font-mono">{runAs.user}</span> on this machine,
      with its home folder at <span className="font-mono break-all">{runAs.home}</span>. Run the
      commands below exactly as shown, so they install and sign in the program for that user.
    </p>
  )
}

function DockerNote({ docker }: { docker: EngineDocker }) {
  return (
    <p className="text-sm text-muted-foreground">
      OpenAlgo runs in the Docker container <span className="font-mono">{docker.container}</span>.
      Run the commands below on the machine that runs Docker, with sudo if your Docker needs it:
      they install and sign in the program inside the container, where it and your sign-in stay on
      the <span className="font-mono">{docker.volume}</span> volume when the image is updated.
    </p>
  )
}

function EngineRow({
  engine,
  runAs,
  docker,
  open,
  onToggle,
  ...rescan
}: RowProps & {
  runAs: EngineRunAs | null | undefined
  docker: EngineDocker | null | undefined
  open: boolean
  onToggle: () => void
}) {
  const queryClient = useQueryClient()
  const step = engine.set_up_step
  /** Why the last press took no step, shown only while that step is still the next one. */
  const [stopped, setStopped] = useState<{ step: EngineSetUpStep; why: string } | null>(null)
  if (stopped && stopped.step !== step) setStopped(null)
  const setUp = useMutation({
    mutationFn: (shown: EngineSetUpStep) =>
      setUpEngine(engine.kind, shown, engine.tests_after_sign_in),
    onMutate: () => setStopped(null),
    onSuccess: (snapshot) => {
      storeSnapshot(queryClient, snapshot)
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.signIn(engine.kind) })
    },
    onError: (cause, shown) =>
      setStopped({
        step: shown,
        why: engineErrorMessage(cause, `OpenAlgo could not set up ${engine.title}. Try again.`),
      }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
  })
  const toggle = () => {
    if (open) setStopped(null)
    onToggle()
  }
  const act = () => {
    if (step && !setUp.isPending) setUp.mutate(step)
    onToggle()
  }
  const state = engineRowState(engine)
  const { status, action } = engineStatus(engine, open)
  const commands =
    state === 'signed_out' ||
    (state === 'not_installed' && !engine.checking && engine.own_copy?.state !== 'installing')
  return (
    <SettingsItem
      heading
      title={engine.title}
      status={status}
      action={action}
      open={open}
      onToggle={toggle}
      onAction={act}
    >
      {stopped ? (
        <p role="alert" className="text-sm break-words text-loss">
          {stopped.why}
        </p>
      ) : null}
      {runAs && commands ? <RunAsNote runAs={runAs} /> : null}
      {docker && commands ? <DockerNote docker={docker} /> : null}
      <RowBody state={state} engine={engine} {...rescan} />
    </SettingsItem>
  )
}

/**
 * The engines as rows of the AI settings: the programs found on this machine,
 * then the rest folded under More providers.
 */
export function EngineRows() {
  const queryClient = useQueryClient()
  const [rescanError, setRescanError] = useState<string | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  /** The open rows, and whether each stood under More providers when it was opened: it stays
   * there until it is closed, so a step that finishes does not move it away. */
  const [opened, setOpened] = useState<ReadonlyMap<EngineKind, boolean>>(new Map())

  const listing = useQuery({
    queryKey: engineQueryKeys.list(),
    queryFn: getEngines,
    retry: false,
    refetchInterval: (query) => pollMs(query.state.data?.engines ?? []),
  })

  const rescan = useMutation({
    mutationFn: (signedIn: EngineKind | undefined) => refreshEngines(signedIn),
    onMutate: () => setRescanError(null),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
    onError: (cause) =>
      setRescanError(engineErrorMessage(cause, 'OpenAlgo could not start a new check.')),
  })

  const data = listing.data
  const refreshing = data?.refreshing === true
  const engines = data?.engines ?? []
  const isMore = (engine: EngineSnapshot) =>
    opened.get(engine.kind) ?? !engineStatus(engine).featured
  const featured = engines.filter((engine) => !isMore(engine))
  const more = engines.filter(isMore)
  const toggle = (engine: EngineSnapshot) =>
    setOpened((rows) => {
      const next = new Map(rows)
      if (!next.delete(engine.kind)) next.set(engine.kind, isMore(engine))
      return next
    })
  const rowFor = (engine: EngineSnapshot) => (
    <EngineRow
      key={engine.kind}
      engine={engine}
      runAs={data?.run_as}
      docker={data?.docker}
      open={opened.has(engine.kind)}
      onToggle={() => toggle(engine)}
      onRescan={(signedIn) => rescan.mutate(signedIn)}
      rescanBusy={rescan.isPending || refreshing}
      commandShell={data?.command_shell ?? 'sh'}
    />
  )

  return (
    <>
      {listing.isLoading || (engines.length === 0 && refreshing) ? (
        <div className="space-y-2 px-4 py-3" aria-busy="true">
          <span className="sr-only">Looking for engines on the machine running OpenAlgo</span>
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-4 w-28" />
        </div>
      ) : null}

      {listing.isError ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 px-4 py-3">
          <p className="min-w-0 flex-1 text-sm text-loss">
            {engineErrorMessage(listing.error, 'OpenAlgo could not list the engines.')}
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

      {featured.map(rowFor)}

      {more.length > 0 ? (
        <SettingsFold
          title="More providers"
          value={String(more.length)}
          open={moreOpen}
          onToggle={() => setMoreOpen(!moreOpen)}
        >
          {more.map(rowFor)}
        </SettingsFold>
      ) : null}

      {rescanError ? (
        <p role="alert" className="px-4 py-3 text-sm text-loss">
          {rescanError}
        </p>
      ) : null}
    </>
  )
}

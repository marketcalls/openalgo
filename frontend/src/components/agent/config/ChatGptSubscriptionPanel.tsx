import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useState } from 'react'
import {
  agentQueryKeys,
  CHATGPT_SIGN_IN_TOOL_FILE,
  CHATGPT_SIGN_IN_TOOL_URL,
  type ChatGptDisconnect,
  type ChatGptImportCode,
  type ChatGptLogin,
  type ChatGptStatus,
  cancelChatGptLogin,
  createChatGptImportCode,
  type DisconnectChatGptOptions,
  disconnectChatGpt,
  getChatGptStatus,
  isDirectSignInRefused,
  startChatGptLogin,
} from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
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
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { CopyButton } from './CopyButton'
import {
  type ChatGptPanelState,
  chatGptAuthorizeLink,
  chatGptPanelState,
  isPlainHttpRemote,
  loginOutcome,
  serverSentence,
  signInToolCommand,
} from './chatGptSignIn'
import { formatCountdown } from './deviceSignIn'
import { useSecondsLeft } from './useSecondsLeft'

const POLL_MS = 2000

/** Where OpenAI's UI guidelines send "Manage usage" (developers.openai.com/siwc/ui-ux-guidelines, read 4 Dec 2026). */
const CHATGPT_USAGE_URL = 'https://chatgpt.com/settings/usage'

const DIRECT_REFUSED =
  'This browser is not on the machine running OpenAlgo, so the sign-in cannot start here. Use the sign-in tool on your own computer instead.'

const SETTINGS_SENTENCE =
  "OpenAI has not confirmed that OpenAlgo's access was withdrawn, so remove OpenAlgo's access in your ChatGPT Settings as well."

function codeIsLive(code: ChatGptImportCode | null): boolean {
  return code !== null && code.expires_at * 1000 > Date.now()
}

function Countdown({ expiresAt, expired }: { expiresAt: number | null; expired: string }) {
  const remaining = useSecondsLeft(expiresAt)
  if (remaining === null) return null
  return (
    <p className="text-xs tabular-nums text-muted-foreground">
      {remaining > 0 ? `Expires in ${formatCountdown(remaining)}` : expired}
    </p>
  )
}

function Outcome({ login }: { login: ChatGptLogin }) {
  const sentence = loginOutcome(login)
  if (!sentence) return null
  return (
    <output
      className={cn(
        'block rounded-md border px-3 py-2 text-sm',
        login.state === 'failed'
          ? 'border-destructive/50 text-destructive'
          : 'border-border text-muted-foreground'
      )}
    >
      {sentence}
    </output>
  )
}

function DirectSignIn({
  starting,
  busy,
  onStart,
}: {
  starting: boolean
  busy: boolean
  onStart: () => void
}) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Continue with ChatGPT opens OpenAI's own sign-in page in a new tab. Sign in with the account
        your ChatGPT plan belongs to and allow plan usage. Your password stays with OpenAI, and
        OpenAlgo keeps only the sign-in OpenAI hands back, encrypted in this instance's database.
      </p>
      <Button type="button" disabled={busy} onClick={onStart}>
        {starting ? 'Opening the sign-in page' : 'Continue with ChatGPT'}
      </Button>
    </div>
  )
}

function Waiting({
  login,
  link,
  cancelling,
  onCancel,
}: {
  login: ChatGptLogin
  link: string | null
  cancelling: boolean
  onCancel: () => void
}) {
  return (
    <div className="space-y-3 rounded-lg border border-border bg-muted/40 p-4">
      <p className="text-sm font-medium">Waiting for you to finish signing in</p>
      {link ? (
        <p className="text-sm">
          OpenAI's sign-in page opened in a new tab. Sign in there with the account your ChatGPT
          plan belongs to, and allow plan usage. If no tab opened,{' '}
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium underline underline-offset-4"
          >
            open OpenAI's sign-in page
          </a>
          .
        </p>
      ) : (
        <p className="text-sm">
          A ChatGPT sign-in is already waiting, started from another tab or window. Finish it there,
          or cancel it and start again.
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Come back here when you are done. This section notices on its own within a few seconds.
      </p>
      <Countdown
        key={login.expires_at ?? 'none'}
        expiresAt={login.expires_at}
        expired="This sign-in has expired. Cancel it and start again."
      />
      <Button type="button" size="sm" variant="outline" disabled={cancelling} onClick={onCancel}>
        {cancelling ? 'Cancelling' : 'Cancel sign-in'}
      </Button>
    </div>
  )
}

function CommandLine({ command }: { command: string }) {
  return (
    <div className="mt-2 flex flex-wrap items-start gap-2">
      <code className="block min-w-0 flex-1 rounded-md border border-border bg-muted px-3 py-2 font-mono text-xs break-all">
        {command}
      </code>
      <CopyButton text={command} label="Copy command" />
    </div>
  )
}

function ImportCodeCard({
  code,
  issuing,
  onIssue,
}: {
  code: ChatGptImportCode
  issuing: boolean
  onIssue: () => void
}) {
  const remaining = useSecondsLeft(code.expires_at)
  if (remaining === null || remaining <= 0) {
    return (
      <div className="mt-2 space-y-2 rounded-lg border border-border bg-muted/40 p-3">
        <p className="text-sm text-muted-foreground">This code has expired. Get a new code.</p>
        <Button type="button" size="sm" variant="outline" disabled={issuing} onClick={onIssue}>
          {issuing ? 'Getting a code' : 'Get a new code'}
        </Button>
      </div>
    )
  }
  return (
    <div className="mt-2 space-y-2 rounded-lg border border-border bg-muted/40 p-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-mono text-2xl font-semibold tracking-wider break-all select-all">
          {code.code}
        </span>
        <CopyButton text={code.code} label="Copy code" />
      </div>
      <p className="text-xs tabular-nums text-muted-foreground">
        Expires in {formatCountdown(remaining)}
      </p>
      <p className="text-xs text-muted-foreground">
        Enter this code only in the sign-in tool on your own computer. If anything else asks you for
        it, get a new code.
      </p>
    </div>
  )
}

function TransferSignIn({
  refusal,
  importCode,
  issuing,
  onIssue,
}: {
  refusal: string | null
  importCode: ChatGptImportCode | null
  issuing: boolean
  onIssue: () => void
}) {
  const origin = window.location.origin
  return (
    <div className="space-y-4">
      <div className="space-y-2 text-sm">
        <p className="font-medium">Sign in on your own computer</p>
        {refusal ? <p>{refusal}</p> : null}
        <p className="text-muted-foreground">
          This browser is not on the machine running OpenAlgo, as on a remote server or a Docker
          install. OpenAI's sign-in page can only hand a sign-in back to the computer the browser
          runs on, so it cannot reach this server directly.
        </p>
        <p className="text-muted-foreground">
          Instead, run OpenAlgo's sign-in tool on your own computer. It opens OpenAI's sign-in page
          there, then sends the sign-in to this server with a one-time import code from this page.
          This server checks the sign-in with OpenAI before it keeps it.
        </p>
      </div>

      {isPlainHttpRemote(origin) ? (
        <Alert variant="warning">
          <AlertDescription>
            This page is open over plain http, so a sign-in sent to this address would cross the
            network unencrypted. The sign-in tool sends it only to an https address or to OpenAlgo
            on the same computer. Open OpenAlgo over https, then come back to this page.
          </AlertDescription>
        </Alert>
      ) : null}

      <ol className="list-decimal space-y-4 pl-5 text-sm">
        <li>
          <a
            href={CHATGPT_SIGN_IN_TOOL_URL}
            download={CHATGPT_SIGN_IN_TOOL_FILE}
            className="font-medium underline underline-offset-4"
          >
            Download the sign-in tool
          </a>{' '}
          from this server. It is one file, {CHATGPT_SIGN_IN_TOOL_FILE}, and needs Python 3 on your
          computer.
        </li>
        <li>
          Get an import code. It works once, for ten minutes.
          {importCode ? (
            <ImportCodeCard
              key={importCode.expires_at}
              code={importCode}
              issuing={issuing}
              onIssue={onIssue}
            />
          ) : (
            <div className="mt-2">
              <Button type="button" size="sm" disabled={issuing} onClick={onIssue}>
                {issuing ? 'Getting a code' : 'Get an import code'}
              </Button>
            </div>
          )}
        </li>
        <li>
          On your computer, open a terminal in the folder you saved the tool to and run:
          <CommandLine command={signInToolCommand(origin)} />
          <p className="mt-2 text-muted-foreground">
            On Windows, type py in place of python3. The tool opens OpenAI's sign-in page in your
            browser. Sign in with the account your ChatGPT plan belongs to and allow plan usage,
            then enter the import code when the tool asks for it.
          </p>
        </li>
        <li>
          Come back here. This section notices on its own within a few seconds once the sign-in
          arrives.
        </li>
      </ol>
    </div>
  )
}

function Welcome({ onDismiss }: { onDismiss: () => void }) {
  return (
    <div className="space-y-2 rounded-lg border border-border bg-muted/40 p-4">
      <p className="text-sm font-medium">You're using your ChatGPT plan</p>
      <p className="text-sm text-muted-foreground">
        Eligible usage in OpenAlgo's agent uses your ChatGPT plan. Manage usage in your ChatGPT
        settings.
      </p>
      <Button type="button" size="sm" variant="outline" onClick={onDismiss}>
        Got it
      </Button>
    </div>
  )
}

function SignedIn({
  status,
  welcome,
  onDismissWelcome,
  disconnecting,
  busy,
  onDisconnect,
}: {
  status: ChatGptStatus
  welcome: boolean
  onDismissWelcome: () => void
  disconnecting: boolean
  busy: boolean
  onDisconnect: () => void
}) {
  return (
    <div className="space-y-4">
      {welcome ? <Welcome onDismiss={onDismissWelcome} /> : null}
      <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
        <div className="min-w-0">
          <dt className="text-xs text-muted-foreground">Signed in as</dt>
          <dd className="break-all">{status.email ?? 'ChatGPT did not report an email'}</dd>
        </div>
        <div className="min-w-0">
          <dt className="text-xs text-muted-foreground">ChatGPT plan</dt>
          <dd>{status.plan_usage_allowed ? 'Plan usage allowed' : 'Plan usage not allowed'}</dd>
        </div>
        {status.fingerprint ? (
          <div className="min-w-0">
            <dt className="text-xs text-muted-foreground">Credential</dt>
            <dd className="font-mono text-xs break-all">{status.fingerprint}</dd>
          </div>
        ) : null}
        <div className="min-w-0">
          <dt className="text-xs text-muted-foreground">Signed in from</dt>
          <dd>
            {status.transferred
              ? 'Your own computer, with the sign-in tool'
              : 'The machine running OpenAlgo'}
          </dd>
        </div>
      </dl>
      {status.plan_usage_allowed ? null : (
        <p className="text-sm text-destructive">
          This sign-in does not allow plan usage, so chatgpt/ models cannot run on it. Disconnect,
          then sign in again and allow plan usage on OpenAI's page.
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Turns on a <span className="font-mono">chatgpt/</span> model use your ChatGPT plan and carry
        no per-token price here. The same model under <span className="font-mono">openai/</span>{' '}
        still spends API credits.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onDisconnect}>
          {disconnecting ? 'Disconnecting' : 'Disconnect'}
        </Button>
        <a
          href={CHATGPT_USAGE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="text-sm underline underline-offset-4"
        >
          Manage usage
        </a>
      </div>
    </div>
  )
}

/** The server's sentence already says what to do in ChatGPT Settings, so the panel's own is only its fallback. */
function DisconnectOutcome({ result }: { result: ChatGptDisconnect }) {
  const fallback = result.revoked
    ? "Disconnected. OpenAI withdrew OpenAlgo's access to your ChatGPT plan."
    : 'Disconnected. OpenAlgo deleted its copy of your ChatGPT sign-in.'
  return (
    <output className="block space-y-1 rounded-md border border-border px-3 py-2 text-sm text-muted-foreground">
      <span className="block">{result.message || fallback}</span>
      {result.message || result.revoked ? null : <span className="block">{SETTINGS_SENTENCE}</span>}
    </output>
  )
}

function SavedAccount({
  email,
  removing,
  busy,
  onRemove,
}: {
  email: string | null
  removing: boolean
  busy: boolean
  onRemove: () => void
}) {
  return (
    <div className="space-y-2 rounded-lg border border-border p-4">
      <p className="text-sm font-medium">Saved ChatGPT account</p>
      <p className="text-sm break-words text-muted-foreground">
        {`OpenAlgo keeps the ChatGPT account it was last signed in to${email ? ` (${email})` : ''}. `}
        The next sign-in has to use that same account. To sign in with a different ChatGPT account,
        remove the saved account first.
      </p>
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onRemove}>
        {removing ? 'Removing the saved account' : 'Remove saved ChatGPT account'}
      </Button>
    </div>
  )
}

function DisconnectDialog({
  open,
  transferred,
  onClose,
  onConfirm,
}: {
  open: boolean
  transferred: boolean
  onClose: () => void
  onConfirm: () => void
}) {
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Disconnect your ChatGPT plan</AlertDialogTitle>
          <AlertDialogDescription>
            {transferred
              ? "OpenAlgo deletes its copy of your ChatGPT sign-in. OpenAI cannot yet withdraw a sign-in that was transferred from your own computer, so remove OpenAlgo's access in your ChatGPT Settings as well."
              : "OpenAlgo deletes its copy of your ChatGPT sign-in and asks OpenAI to withdraw OpenAlgo's access."}{' '}
            Any model you registered under chatgpt/ stays in the list and stops working until you
            sign in again.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep it connected</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>Disconnect</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

function Notices({
  state,
  status,
  disconnected,
}: {
  state: ChatGptPanelState
  status: ChatGptStatus | undefined
  disconnected: ChatGptDisconnect | null
}) {
  const signedOut = state === 'signed_out' || state === 'transfer'
  return (
    <>
      {status?.old_sign_in_removed && !status.authorised ? (
        <Alert variant="warning">
          <AlertDescription>
            Your earlier ChatGPT sign-in was removed when OpenAlgo moved to OpenAI's own Sign in
            with ChatGPT. Sign in again below to keep using your chatgpt/ models.
          </AlertDescription>
        </Alert>
      ) : null}
      {signedOut && status && !disconnected ? <Outcome login={status.login} /> : null}
      {disconnected && state !== 'signed_in' ? <DisconnectOutcome result={disconnected} /> : null}
    </>
  )
}

function Loading() {
  return (
    <div className="space-y-2" aria-busy="true">
      <span className="sr-only">Checking whether a ChatGPT plan is signed in</span>
      <Skeleton className="h-4 w-64" />
      <Skeleton className="h-9 w-40" />
    </div>
  )
}

function Unavailable({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <Alert variant="warning">
      <AlertDescription className="space-y-2">
        <p>
          {serverSentence(error) ?? 'OpenAlgo could not read whether a ChatGPT plan is signed in.'}
        </p>
        <Button type="button" variant="outline" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </AlertDescription>
    </Alert>
  )
}

interface PanelBodyProps {
  state: ChatGptPanelState
  status: ChatGptStatus | undefined
  statusError: unknown
  onRetry: () => void
  authorizeLink: string | null
  directRefusal: string | null
  importCode: ChatGptImportCode | null
  welcome: boolean
  onDismissWelcome: () => void
  busy: boolean
  starting: boolean
  cancelling: boolean
  issuing: boolean
  disconnecting: boolean
  removingAccount: boolean
  onStart: () => void
  onCancel: () => void
  onIssue: () => void
  onDisconnect: () => void
  onRemoveAccount: () => void
}

function SignedOut({
  status,
  removing,
  busy,
  onRemove,
  children,
}: {
  status: ChatGptStatus | undefined
  removing: boolean
  busy: boolean
  onRemove: () => void
  children: ReactNode
}) {
  return (
    <div className="space-y-4">
      {children}
      {status?.account_saved ? (
        <SavedAccount email={status.email} removing={removing} busy={busy} onRemove={onRemove} />
      ) : null}
    </div>
  )
}

function PanelBody(props: PanelBodyProps) {
  const { state, status } = props
  switch (state) {
    case 'loading':
      return <Loading />
    case 'unavailable':
      return <Unavailable error={props.statusError} onRetry={props.onRetry} />
    case 'signed_out':
      return (
        <SignedOut
          status={status}
          removing={props.removingAccount}
          busy={props.busy}
          onRemove={props.onRemoveAccount}
        >
          <DirectSignIn starting={props.starting} busy={props.busy} onStart={props.onStart} />
        </SignedOut>
      )
    case 'transfer':
      return (
        <SignedOut
          status={status}
          removing={props.removingAccount}
          busy={props.busy}
          onRemove={props.onRemoveAccount}
        >
          <TransferSignIn
            refusal={props.directRefusal}
            importCode={props.importCode}
            issuing={props.issuing}
            onIssue={props.onIssue}
          />
        </SignedOut>
      )
    case 'waiting':
      return status ? (
        <Waiting
          login={status.login}
          link={props.authorizeLink}
          cancelling={props.cancelling}
          onCancel={props.onCancel}
        />
      ) : null
    case 'signed_in':
      return status ? (
        <SignedIn
          status={status}
          welcome={props.welcome}
          onDismissWelcome={props.onDismissWelcome}
          disconnecting={props.disconnecting}
          busy={props.busy}
          onDisconnect={props.onDisconnect}
        />
      ) : null
  }
}

export function ChatGptSubscriptionPanel() {
  const queryClient = useQueryClient()
  const statusKey = agentQueryKeys.chatgpt()
  const [authorizeLink, setAuthorizeLink] = useState<string | null>(null)
  const [directRefusal, setDirectRefusal] = useState<string | null>(null)
  const [importCode, setImportCode] = useState<ChatGptImportCode | null>(null)
  const [disconnected, setDisconnected] = useState<ChatGptDisconnect | null>(null)
  const [welcome, setWelcome] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmingDisconnect, setConfirmingDisconnect] = useState(false)

  const query = useQuery({
    queryKey: statusKey,
    queryFn: async () => {
      const previous = queryClient.getQueryData<ChatGptStatus>(statusKey)
      const next = await getChatGptStatus()
      if (previous && previous.authorised !== next.authorised) {
        void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
        void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      }
      return next
    },
    retry: false,
    staleTime: 15_000,
    refetchInterval: (entry) =>
      entry.state.data?.login.state === 'pending' || codeIsLive(importCode) ? POLL_MS : false,
    // OpenAI's page or the sign-in tool has the trader's attention for the
    // whole wait, so this tab is hidden exactly when the poll matters.
    refetchIntervalInBackground: true,
  })

  const status = query.data
  const state = chatGptPanelState({
    status,
    isError: query.isError,
    directRefused: directRefusal !== null,
  })

  const authorised = status?.authorised
  const [seenAuthorised, setSeenAuthorised] = useState(authorised)
  if (!Object.is(authorised, seenAuthorised)) {
    setSeenAuthorised(authorised)
    setWelcome(seenAuthorised === false && authorised === true)
    if (authorised === true) {
      setImportCode(null)
      setAuthorizeLink(null)
    }
  }

  const loginState = status?.login.state
  const [seenLoginState, setSeenLoginState] = useState(loginState)
  if (!Object.is(loginState, seenLoginState)) {
    setSeenLoginState(loginState)
    if (loginState !== 'pending') setAuthorizeLink(null)
  }

  const refreshStatus = () => queryClient.invalidateQueries({ queryKey: statusKey })

  const writeLogin = (login: ChatGptLogin) =>
    queryClient.setQueryData<ChatGptStatus>(statusKey, (previous) =>
      previous ? { ...previous, login } : previous
    )

  const cancel = useMutation({
    mutationFn: cancelChatGptLogin,
    onSuccess: (login) => {
      setAuthorizeLink(null)
      writeLogin(login)
      void refreshStatus()
    },
    onError: (cause) =>
      setActionError(serverSentence(cause) ?? 'The sign-in could not be cancelled. Try again.'),
  })

  const start = useMutation({
    mutationFn: startChatGptLogin,
    onMutate: () => {
      setActionError(null)
      setDisconnected(null)
      setWelcome(false)
    },
    onSuccess: (started) => {
      const link = chatGptAuthorizeLink(started.authorization_url)
      if (!link) {
        setActionError(
          'OpenAlgo did not get a valid OpenAI sign-in page back, so nothing was opened. Try again.'
        )
        cancel.mutate()
        return
      }
      setAuthorizeLink(link)
      window.open(link, '_blank', 'noopener,noreferrer')
      writeLogin({
        state: 'pending',
        flow_id: started.flow_id || null,
        expires_at: started.expires_at,
        message: '',
      })
      void refreshStatus()
    },
    onError: (cause) => {
      if (isDirectSignInRefused(cause)) {
        setDirectRefusal(serverSentence(cause) ?? DIRECT_REFUSED)
        return
      }
      setActionError(serverSentence(cause) ?? 'The ChatGPT sign-in could not be started.')
    },
  })

  const issueCode = useMutation({
    mutationFn: createChatGptImportCode,
    onMutate: () => {
      setActionError(null)
      setDisconnected(null)
      setImportCode(null)
    },
    onSuccess: (code) => {
      setImportCode(code)
      void refreshStatus()
    },
    onError: (cause) =>
      setActionError(serverSentence(cause) ?? 'OpenAlgo could not make an import code. Try again.'),
  })

  const disconnect = useMutation({
    mutationFn: (options: DisconnectChatGptOptions) => disconnectChatGpt(options),
    onMutate: () => setActionError(null),
    onSuccess: (result) => {
      setDisconnected(result)
      void refreshStatus()
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
    },
    onError: (cause, options) =>
      setActionError(
        serverSentence(cause) ??
          (options.forgetAccount
            ? 'The saved ChatGPT account could not be removed. Try again.'
            : 'The ChatGPT plan could not be disconnected.')
      ),
  })

  const removingAccount = disconnect.isPending && disconnect.variables?.forgetAccount === true
  const busy = start.isPending || cancel.isPending || issueCode.isPending || disconnect.isPending

  return (
    <Card id="chatgpt-plan">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          ChatGPT plan
          {state === 'signed_in' ? <Badge variant="secondary">Signed in</Badge> : null}
        </CardTitle>
        <CardDescription>
          Use your ChatGPT plan for the agent. A model registered under{' '}
          <span className="font-mono">chatgpt/</span> runs with usage included in your ChatGPT plan;
          the same model under <span className="font-mono">openai/</span> spends API credits from an
          API key. Sign in once here and the <span className="font-mono">chatgpt/</span> models can
          run.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-4">
        <Notices state={state} status={status} disconnected={disconnected} />
        <PanelBody
          state={state}
          status={status}
          statusError={query.error}
          onRetry={() => {
            void query.refetch()
          }}
          authorizeLink={authorizeLink}
          directRefusal={directRefusal}
          importCode={importCode}
          welcome={welcome}
          onDismissWelcome={() => setWelcome(false)}
          busy={busy}
          starting={start.isPending}
          cancelling={cancel.isPending}
          issuing={issueCode.isPending}
          disconnecting={disconnect.isPending && !removingAccount}
          removingAccount={removingAccount}
          onStart={() => start.mutate()}
          onCancel={() => cancel.mutate()}
          onIssue={() => issueCode.mutate()}
          onDisconnect={() => setConfirmingDisconnect(true)}
          onRemoveAccount={() => disconnect.mutate({ forgetAccount: true })}
        />
        {actionError ? (
          <Alert variant="destructive">
            <AlertDescription>{actionError}</AlertDescription>
          </Alert>
        ) : null}
      </CardContent>

      <DisconnectDialog
        open={confirmingDisconnect}
        transferred={status?.transferred === true}
        onClose={() => setConfirmingDisconnect(false)}
        onConfirm={() => {
          setConfirmingDisconnect(false)
          disconnect.mutate({})
        }}
      />
    </Card>
  )
}

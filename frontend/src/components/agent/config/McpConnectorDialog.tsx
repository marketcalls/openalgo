import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { MoreHorizontal } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import {
  addMcpConnector,
  cancelNewMcpSignIn,
  finishNewMcpSignIn,
  getMcpSignInStatus,
  type McpConnector,
  type McpConnectorAdd,
  type McpProbe,
  type McpSignInStatus,
  mcpErrorMessage,
  mcpQueryKeys,
  probeMcpServer,
  startNewMcpSignIn,
} from '@/api/agentMcp'
import { Alert, AlertDescription } from '@/components/ui/alert'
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
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import {
  McpSignInMethodFields,
  ownClientOf,
  type SignInDraft,
  signInDraftProblem,
} from './McpSignInMethod'
import { composedValue, type HeaderDraft, headerRowsProblem, headersFromPaste } from './mcpHeaders'
import {
  connectorUrlProblem,
  type PastedConnector,
  readMcpPaste,
  type SkippedServer,
} from './mcpPaste'
import { useSignInTold } from './mcpSignInTold'

const MAX_TITLE = 80
const POLL_MS = 1500

function PasteBox({ onFill }: { onFill: (connector: PastedConnector) => void }) {
  const id = useId()
  const hintId = useId()
  const pasteRef = useRef<HTMLTextAreaElement>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [choices, setChoices] = useState<PastedConnector[]>([])
  const [skipped, setSkipped] = useState<SkippedServer[]>([])

  const read = () => {
    const field = pasteRef.current
    const text = field?.value ?? ''
    if (field) field.value = ''
    const paste = readMcpPaste(text)
    setChoices([])
    setSkipped([])
    if (!paste) {
      setMessage('Paste something first.')
      return
    }
    if (!paste.ok) {
      setMessage(paste.message)
      return
    }
    setMessage(null)
    setSkipped(paste.skipped)
    if (paste.connectors.length === 1) onFill(paste.connectors[0] as PastedConnector)
    else setChoices(paste.connectors)
  }

  return (
    <details className="rounded-md border border-border px-3 py-2">
      <summary className="cursor-pointer text-sm">Paste a configuration instead</summary>
      <div className="mt-2 space-y-2">
        <Label htmlFor={id}>Paste a connector</Label>
        <p id={hintId} className="text-xs text-muted-foreground">
          A claude mcp add line, an mcpServers block or a vendor's connector.json. The box is
          cleared as soon as it is read, and header values are sent only when you add the connector.
        </p>
        <Textarea
          ref={pasteRef}
          id={id}
          aria-describedby={hintId}
          rows={3}
          spellCheck={false}
          autoComplete="off"
          className="font-mono text-xs"
        />
        <Button type="button" size="sm" variant="outline" onClick={read}>
          Fill in
        </Button>
        {message ? <p className="text-sm text-destructive">{message}</p> : null}
        {skipped.map((item) => (
          <p key={item.name} className="text-xs text-muted-foreground">
            Skipped {item.name}: {item.reason}
          </p>
        ))}
        {choices.length > 1 ? (
          <div className="space-y-2">
            <p className="text-sm">That lists {choices.length} servers. Choose the one to add:</p>
            <div className="flex flex-wrap gap-2">
              {choices.map((choice) => (
                <Button
                  key={`${choice.name}-${choice.url}`}
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setChoices([])
                    onFill(choice)
                  }}
                >
                  {choice.title}
                </Button>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </details>
  )
}

interface Details {
  title: string
  useFor: string
  signIn: SignInDraft
  later: boolean
}

function headerValues(rows: HeaderDraft[]): Record<string, string> {
  return Object.fromEntries(
    rows.filter((row) => row.name.trim()).map((row) => [row.name.trim(), composedValue(row)])
  )
}

function detailsFrom(probe: McpProbe, pasted: PastedConnector | null): Details {
  const headers = pasted ? headersFromPaste(pasted.headers) : []
  const method = headers.length > 0 && probe.detected !== 'oauth' ? 'header' : probe.detected
  return {
    title: (pasted?.title || probe.name).slice(0, MAX_TITLE),
    useFor: pasted?.useFor ?? '',
    signIn: {
      method,
      client: probe.registration ? 'register' : 'own',
      clientId: '',
      clientSecret: '',
      headers,
    },
    later: false,
  }
}

function bodyOf(probe: McpProbe, details: Details): McpConnectorAdd {
  const signIn = details.signIn
  const client = ownClientOf(signIn)
  return {
    url: probe.url,
    title: details.title.trim(),
    use_for: details.useFor.trim(),
    headers: headerValues(signIn.headers),
    auth_method: signIn.method,
    ...(signIn.method === 'oauth' && details.later ? { sign_in_later: true } : {}),
    ...(client ? { client } : {}),
  }
}

function detailsProblem(details: Details): string | null {
  const title = details.title.trim()
  if (!title) return 'Enter a name for the connector.'
  if (title.length > MAX_TITLE) return `Keep the name under ${MAX_TITLE} characters.`
  return signInDraftProblem(details.signIn) ?? headerRowsProblem(details.signIn.headers)
}

function submitLabel(details: Details): string {
  if (details.signIn.method !== 'oauth') return 'Test and add'
  return details.later ? 'Add' : 'Sign in and add'
}

interface Waiting {
  key: string
  flow: McpSignInStatus
}

function endedSentence(flow: McpSignInStatus, title: string): string {
  if (flow.state === 'expired')
    return 'The sign-in took too long and was ended, so nothing was saved. Try again.'
  if (flow.state === 'cancelled') return 'The sign-in was cancelled, so nothing was saved.'
  return flow.message ?? `Signing in to ${title} did not finish, so nothing was saved. Try again.`
}

/** The new connector's sign-in, from the server's page to a saved and tested connector. */
function useNewSignIn(
  title: string,
  onAdded: (connector: McpConnector) => void,
  onProblem: (text: string) => void
) {
  const queryClient = useQueryClient()
  const [waiting, setWaiting] = useState<Waiting | null>(null)

  const finish = useMutation({
    mutationFn: (flowId: string) => finishNewMcpSignIn(flowId),
    onSuccess: (connector) => {
      setWaiting(null)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
      if (connector) onAdded(connector)
    },
    onError: (cause) => {
      setWaiting(null)
      onProblem(mcpErrorMessage(cause, 'OpenAlgo could not save the connector. Try again.'))
    },
  })

  const settle = (current: Waiting, next: McpSignInStatus) => {
    if (next.state === 'succeeded') {
      if (!finish.isPending) finish.mutate(current.flow.flow_id)
      return
    }
    setWaiting(null)
    onProblem(endedSentence(next, title))
  }

  const flowKey = mcpQueryKeys.signIn(waiting?.key ?? '', waiting?.flow.flow_id ?? '')
  useSignInTold(waiting !== null, () => {
    void queryClient.invalidateQueries({ queryKey: flowKey })
  })

  useQuery({
    queryKey: flowKey,
    queryFn: async () => {
      if (!waiting) return null
      try {
        const next = await getMcpSignInStatus(waiting.key, waiting.flow.flow_id)
        if (next.state !== 'waiting') settle(waiting, next)
        return next
      } catch (cause) {
        setWaiting(null)
        onProblem(
          mcpErrorMessage(cause, 'OpenAlgo lost track of this sign-in, so nothing was saved.')
        )
        return null
      }
    },
    enabled: waiting !== null && !finish.isPending,
    refetchInterval: POLL_MS,
    gcTime: 0,
    retry: false,
  })

  const cancel = () => {
    if (waiting) void cancelNewMcpSignIn(waiting.flow.flow_id).catch(() => undefined)
    setWaiting(null)
  }

  return { waiting, setWaiting, finish, cancel }
}

function StepOne({
  url,
  setUrl,
  probing,
  onContinue,
  onFill,
}: {
  url: string
  setUrl: (url: string) => void
  probing: boolean
  onContinue: () => void
  onFill: (pasted: PastedConnector) => void
}) {
  const urlId = useId()
  const urlProblem = url.trim() ? connectorUrlProblem(url) : null
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault()
        onContinue()
      }}
    >
      <div className="space-y-1">
        <Label htmlFor={urlId}>Server address</Label>
        <Input
          id={urlId}
          value={url}
          placeholder="https://mcp.example.com/mcp"
          spellCheck={false}
          autoComplete="off"
          className="font-mono text-xs"
          disabled={probing}
          onChange={(event) => setUrl(event.target.value)}
        />
        {urlProblem ? <p className="text-xs text-destructive">{urlProblem}</p> : null}
        <p className="text-xs text-muted-foreground">
          OpenAlgo looks at the address first and saves nothing until the connector works.
        </p>
      </div>
      <PasteBox onFill={onFill} />
      <DialogFooter>
        <Button type="submit" disabled={probing || !url.trim() || urlProblem !== null}>
          {probing ? 'Looking' : 'Continue'}
        </Button>
      </DialogFooter>
    </form>
  )
}

function MoreMenu({
  details,
  update,
  disabled,
}: {
  details: Details
  update: (patch: Partial<Details>) => void
  disabled: boolean
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          disabled={disabled}
          aria-label="More options"
        >
          <MoreHorizontal className="h-4 w-4" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuCheckboxItem
          checked={details.later}
          disabled={details.signIn.method !== 'oauth'}
          onCheckedChange={(checked) => update({ later: checked === true })}
        >
          Sign in when needed
        </DropdownMenuCheckboxItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function StepTwo({
  probe,
  details,
  update,
  busy,
  onBack,
  onSubmit,
}: {
  probe: McpProbe
  details: Details
  update: (patch: Partial<Details>) => void
  busy: boolean
  onBack: () => void
  onSubmit: () => void
}) {
  const titleId = useId()
  const useForId = useId()
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit()
      }}
    >
      <p className="font-mono text-xs break-all text-muted-foreground">{probe.url}</p>
      <div className="flex items-end gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <Label htmlFor={titleId}>Name</Label>
          <Input
            id={titleId}
            value={details.title}
            maxLength={MAX_TITLE}
            autoComplete="off"
            disabled={busy}
            onChange={(event) => update({ title: event.target.value })}
          />
        </div>
        <MoreMenu details={details} update={update} disabled={busy} />
      </div>
      <div className="space-y-1">
        <Label htmlFor={useForId}>Describe when to use it (optional)</Label>
        <Input
          id={useForId}
          value={details.useFor}
          autoComplete="off"
          disabled={busy}
          onChange={(event) => update({ useFor: event.target.value })}
        />
      </div>
      <McpSignInMethodFields
        draft={details.signIn}
        update={(patch) => update({ signIn: { ...details.signIn, ...patch } })}
        host={probe.host}
        registration={probe.registration}
        disabled={busy}
      />
      {details.later && details.signIn.method === 'oauth' ? (
        <p className="text-xs text-muted-foreground">
          Saved now and switched on. It offers the agent no tool until you sign in; the chat shows a
          sign-in card the first time the agent needs it.
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="outline" disabled={busy} onClick={onBack}>
          Back
        </Button>
        <Button type="submit" disabled={busy}>
          {busy ? 'Working' : submitLabel(details)}
        </Button>
      </DialogFooter>
    </form>
  )
}

function WaitingPanel({
  title,
  waiting,
  saving,
  onCancel,
}: {
  title: string
  waiting: Waiting
  saving: boolean
  onCancel: () => void
}) {
  return (
    <div className="space-y-3 rounded-md border border-border bg-muted/40 p-3">
      <p className="text-sm">
        {saving
          ? `Signed in. Testing ${title} and saving it.`
          : `${title}'s sign-in page opened in a new tab. Sign in there, allow OpenAlgo, then press Connect on OpenAlgo's last check. Nothing is saved until then.`}
      </p>
      {!saving && waiting.flow.authorization_url ? (
        <p className="text-xs">
          If no tab opened,{' '}
          <a
            href={waiting.flow.authorization_url}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium underline underline-offset-4"
          >
            open the sign-in page
          </a>
          .
        </p>
      ) : null}
      <Button type="button" size="sm" variant="outline" disabled={saving} onClick={onCancel}>
        Cancel
      </Button>
    </div>
  )
}

export interface McpConnectorDialogProps {
  onClose: () => void
  /** A connector was saved, tested and switched on. */
  onAdded: (connector: McpConnector) => void
}

/**
 * Add a custom connector in two steps: look at its address, then choose how
 * it signs in. Nothing is saved until it answers with those settings, except
 * a connector saved to sign in when needed.
 */
export function McpConnectorDialog({ onClose, onAdded }: McpConnectorDialogProps) {
  const queryClient = useQueryClient()
  const [url, setUrl] = useState('')
  const [pasted, setPasted] = useState<PastedConnector | null>(null)
  const [probe, setProbe] = useState<McpProbe | null>(null)
  const [details, setDetails] = useState<Details | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const title = details?.title.trim() || probe?.name || 'the connector'
  const signIn = useNewSignIn(title, onAdded, setProblem)

  const look = useMutation({
    mutationFn: (address: string) => probeMcpServer(address.trim()),
    onMutate: () => setProblem(null),
    onSuccess: (found) => {
      setProbe(found)
      setDetails(detailsFrom(found, pasted))
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not reach that address. Try again.')),
  })

  const add = useMutation({
    mutationFn: async (body: McpConnectorAdd) => {
      if (body.auth_method === 'oauth' && !body.sign_in_later) {
        const started = await startNewMcpSignIn(body)
        return { started, connector: null }
      }
      return { started: null, connector: await addMcpConnector(body) }
    },
    onMutate: () => setProblem(null),
    onSuccess: ({ started, connector }) => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
      if (connector) {
        onAdded(connector)
        return
      }
      if (!started) return
      const page = started.sign_in.authorization_url
      if (started.sign_in.state !== 'waiting' || !page) {
        void cancelNewMcpSignIn(started.sign_in.flow_id).catch(() => undefined)
        setProblem('OpenAlgo did not get a sign-in page back, so nothing was opened. Try again.')
        return
      }
      signIn.setWaiting({ key: started.key, flow: started.sign_in })
      window.open(page, '_blank', 'noopener,noreferrer')
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not add the connector. Try again.')),
  })

  const fill = (connector: PastedConnector) => {
    setPasted(connector)
    setUrl(connector.url)
    setProblem(null)
  }

  const submit = () => {
    if (!probe || !details) return
    const found = detailsProblem(details)
    if (found) setProblem(found)
    else add.mutate(bodyOf(probe, details))
  }

  const close = () => {
    signIn.cancel()
    onClose()
  }

  const busy = add.isPending || signIn.waiting !== null || signIn.finish.isPending

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : close())}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Add a custom connector</DialogTitle>
          <DialogDescription>
            {probe
              ? 'Choose how OpenAlgo signs in. It tests the connector with these settings before saving it.'
              : "Enter the MCP server's address. Nothing is saved yet."}
          </DialogDescription>
        </DialogHeader>

        {probe && details ? (
          <StepTwo
            probe={probe}
            details={details}
            update={(patch) => setDetails({ ...details, ...patch })}
            busy={busy}
            onBack={() => {
              setProbe(null)
              setDetails(null)
              setProblem(null)
            }}
            onSubmit={submit}
          />
        ) : (
          <StepOne
            url={url}
            setUrl={setUrl}
            probing={look.isPending}
            onContinue={() => look.mutate(url)}
            onFill={fill}
          />
        )}

        {signIn.waiting ? (
          <WaitingPanel
            title={title}
            waiting={signIn.waiting}
            saving={signIn.finish.isPending}
            onCancel={signIn.cancel}
          />
        ) : null}

        {problem ? (
          <Alert variant="destructive">
            <AlertDescription>{problem}</AlertDescription>
          </Alert>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useId, useRef, useState } from 'react'
import {
  changeMcpSignIn,
  type McpAuthMethod,
  type McpConnector,
  type McpConnectorPatch,
  type McpSavedHeader,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
  updateMcpConnector,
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
import { Button, buttonVariants } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { McpHeaderRows } from './McpHeaderRows'
import type { useMcpSignIn } from './McpSignIn'
import { McpSignInMethodFields } from './McpSignInMethod'
import { McpViewsSwitch } from './McpViewsSwitch'
import { composedValue, type HeaderDraft, headerRowsProblem, headersFromSaved } from './mcpHeaders'
import { connectorUrlProblem } from './mcpPaste'
import {
  AUTO_CONNECT_TEXT,
  type ClientOffer,
  ownClientOf,
  type SignInDraft,
  signInDraftProblem,
} from './mcpSignInDraft'

type SignIn = ReturnType<typeof useMcpSignIn>

const MAX_TITLE = 80

function Row({
  label,
  badge,
  value,
  control,
  children,
}: {
  label: string
  badge?: string | null
  value?: ReactNode
  control?: ReactNode
  children?: ReactNode
}) {
  return (
    <div className="space-y-3 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-sm">
            {label}
            {badge ? (
              <span className="rounded bg-muted px-1.5 py-0.5 text-xs font-medium text-muted-foreground">
                {badge}
              </span>
            ) : null}
          </p>
          {value ? <div className="text-xs text-muted-foreground">{value}</div> : null}
        </div>
        {control}
      </div>
      {children}
    </div>
  )
}

function editedHeaders(rows: HeaderDraft[]): Record<string, string | true> {
  return Object.fromEntries(
    rows
      .filter((row) => row.name.trim())
      .map((row) => {
        const value = composedValue(row)
        return [row.name.trim(), value === '' && row.saved ? true : value]
      })
  )
}

const WAYS: { method: McpAuthMethod; title: string; text: string }[] = [
  {
    method: 'oauth',
    title: 'Browser sign-in',
    text: 'You sign in at the service in a new tab. OpenAlgo keeps the sign-in encrypted and renews it on its own.',
  },
  {
    method: 'auto',
    title: 'Auto-connect',
    text: AUTO_CONNECT_TEXT,
  },
  {
    method: 'header',
    title: 'API key',
    text: 'A key or token you got from the service, sent in a header with every call.',
  },
  {
    method: 'none',
    title: 'No sign-in',
    text: 'The server answers anyone who has its address.',
  },
]

/** The Configuration tab has not looked at the server, so it offers the clients that need no look. */
const CONFIGURATION_OFFER: ClientOffer = {
  registration: true,
  clientDocument: false,
  clientDocumentReady: false,
}

function draftFor(method: McpAuthMethod, connector: McpConnector): SignInDraft {
  return {
    method,
    client: 'register',
    clientId: '',
    clientSecret: '',
    headers: headersFromSaved(connector.headers),
  }
}

function Confirm({
  title,
  text,
  action,
  open,
  onOpenChange,
  onConfirm,
}: {
  title: string
  text: string
  action: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onConfirm: () => void
}) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: 'destructive' })}
            onClick={onConfirm}
          >
            {action}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** The browser sign-in in use: on while signed in; off signs out and deletes the tokens. */
function BrowserSignIn({ connector, signIn }: { connector: McpConnector; signIn: SignIn }) {
  const [confirming, setConfirming] = useState(false)
  const state = connector.oauth?.state ?? 'needs_sign_in'
  const busy =
    signIn.start.isPending || signIn.signOut.isPending || signIn.flow?.state === 'waiting'
  return (
    <>
      <Switch
        checked={state === 'signed_in'}
        disabled={busy}
        aria-label="Browser sign-in"
        onCheckedChange={(next) => (next ? signIn.start.mutate() : setConfirming(true))}
      />
      <Confirm
        title={`Sign out of ${connector.title}?`}
        text="OpenAlgo deletes its sign-in tokens. The agent cannot use the connector until you sign in again."
        action="Sign out"
        open={confirming}
        onOpenChange={setConfirming}
        onConfirm={() => signIn.signOut.mutate()}
      />
    </>
  )
}

function stateOfBrowserSignIn(connector: McpConnector): string {
  switch (connector.oauth?.state) {
    case 'signed_in':
      return 'Signed in.'
    case 'expired':
      return 'OpenAlgo lost access. Reconnect to continue.'
    default:
      return 'Sign-in required.'
  }
}

function stateOfAutoConnect(connector: McpConnector): string {
  return connector.oauth?.state === 'signed_in'
    ? 'Connected with its own client ID.'
    : 'OpenAlgo lost access. Reconnect to get new access with the saved client.'
}

/** Auto-connect in use: Reconnect gets new access with the saved client ID and secret at once. */
function AutoConnectControls({ signIn, onReplace }: { signIn: SignIn; onReplace: () => void }) {
  return (
    <div className="flex gap-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={signIn.start.isPending}
        onClick={() => signIn.start.mutate()}
      >
        {signIn.start.isPending ? 'Reconnecting' : 'Reconnect'}
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={onReplace}>
        Replace client
      </Button>
    </div>
  )
}

function stateOf(method: McpAuthMethod, connector: McpConnector): string | null {
  if (method === 'oauth') return stateOfBrowserSignIn(connector)
  if (method === 'auto') return stateOfAutoConnect(connector)
  return null
}

/** How OpenAlgo connects: one way in use; another is taken only once it answers. */
function ConnectsSection({ connector, signIn }: { connector: McpConnector; signIn: SignIn }) {
  const queryClient = useQueryClient()
  const active = connector.auth_method ?? (connector.oauth ? 'oauth' : 'none')
  const [draft, setDraft] = useState<SignInDraft | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [removingKey, setRemovingKey] = useState(false)
  const change = useMutation({
    mutationFn: (next: SignInDraft) => {
      const client = ownClientOf(next)
      return changeMcpSignIn(connector.key, {
        auth_method: next.method,
        headers: editedHeaders(next.headers),
        ...(client ? { client } : {}),
      })
    },
    onMutate: () => setProblem(null),
    onSuccess: () => {
      setDraft(null)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not change how it connects.')),
  })
  const save = () => {
    if (!draft) return
    const found = signInDraftProblem(draft) ?? headerRowsProblem(draft.headers)
    if (found) setProblem(found)
    else change.mutate(draft)
  }
  const cancel = () => {
    setDraft(null)
    setProblem(null)
  }
  const controlFor = (method: McpAuthMethod) => {
    if (draft) return null
    if (method !== active)
      return (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => setDraft(draftFor(method, connector))}
        >
          {method === 'auto' ? 'Set up' : 'Use this'}
        </Button>
      )
    if (method === 'oauth')
      return (
        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => setDraft({ ...draftFor('oauth', connector), client: 'own' })}
          >
            Replace client
          </Button>
          <BrowserSignIn connector={connector} signIn={signIn} />
        </div>
      )
    if (method === 'auto')
      return (
        <AutoConnectControls
          signIn={signIn}
          onReplace={() => setDraft(draftFor('auto', connector))}
        />
      )
    if (method === 'header')
      return (
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setDraft(draftFor('header', connector))}
          >
            Replace
          </Button>
          <Button
            type="button"
            size="sm"
            variant="danger-outline"
            onClick={() => setRemovingKey(true)}
          >
            Remove
          </Button>
        </div>
      )
    return null
  }
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">How OpenAlgo connects to {connector.title}</h3>
      <div className="divide-y divide-border rounded-md border border-line">
        {WAYS.map((way) => (
          <Row
            key={way.method}
            label={way.title}
            badge={way.method === active ? 'In use' : null}
            value={(way.method === active ? stateOf(way.method, connector) : null) ?? way.text}
            control={controlFor(way.method)}
          >
            {draft?.method === way.method ? (
              <div className="space-y-3 rounded-md border border-border p-3">
                <McpSignInMethodFields
                  draft={draft}
                  update={(patch) => setDraft({ ...draft, ...patch })}
                  host={connector.host}
                  offer={CONFIGURATION_OFFER}
                  disabled={change.isPending}
                  showMethod={false}
                />
                <p className="text-xs text-muted-foreground">
                  {way.method === 'oauth'
                    ? 'OpenAlgo looks at the server again first. Then sign in from the top of this page.'
                    : 'OpenAlgo tests this first and keeps the current way if the server refuses it.'}
                </p>
                {problem ? (
                  <p role="alert" className="text-sm text-loss">
                    {problem}
                  </p>
                ) : null}
                <div className="flex gap-2">
                  <Button type="button" size="sm" disabled={change.isPending} onClick={save}>
                    {change.isPending ? 'Testing' : 'Save'}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={change.isPending}
                    onClick={cancel}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : null}
          </Row>
        ))}
      </div>
      {problem && !draft ? (
        <p role="alert" className="text-sm text-loss">
          {problem}
        </p>
      ) : null}
      <Confirm
        title="Remove the API key?"
        text="OpenAlgo tests the server without it first, and keeps the key if the server refuses."
        action="Remove"
        open={removingKey}
        onOpenChange={setRemovingKey}
        onConfirm={() => change.mutate({ ...draftFor('none', connector), headers: [] })}
      />
    </section>
  )
}

interface DetailsForm {
  title: string
  useFor: string
  description: string
  url: string
  headers: HeaderDraft[]
}

function formOf(connector: McpConnector): DetailsForm {
  return {
    title: connector.title,
    useFor: connector.use_for,
    description: connector.description,
    url: connector.url,
    headers: headersFromSaved(connector.headers),
  }
}

function untouchedHeaders(rows: HeaderDraft[], saved: McpSavedHeader[]): boolean {
  const names = rows.map((row) => row.name.trim()).join('\n')
  return (
    names === saved.map((header) => header.name).join('\n') &&
    rows.every((row) => !row.value.trim())
  )
}

function sameForm(form: DetailsForm, connector: McpConnector): boolean {
  return (
    form.title === connector.title &&
    form.useFor === connector.use_for &&
    form.description === connector.description &&
    form.url === connector.url &&
    untouchedHeaders(form.headers, connector.headers)
  )
}

function savedDetails({ title, use_for, description, url, headers }: McpConnector): string {
  return JSON.stringify([title, use_for, description, url, headers])
}

/** The form once the saved connector changed: what the trader edited stays, the rest follows. */
function rebased(form: DetailsForm, was: McpConnector, now: McpConnector): DetailsForm {
  const saved = formOf(now)
  return {
    title: form.title === was.title ? saved.title : form.title,
    useFor: form.useFor === was.use_for ? saved.useFor : form.useFor,
    description: form.description === was.description ? saved.description : form.description,
    url: form.url === was.url ? saved.url : form.url,
    headers: untouchedHeaders(form.headers, was.headers) ? saved.headers : form.headers,
  }
}

/** Name, when to use it, what it offers and its address. A change switches it off until tested. */
function DetailsRows({ connector }: { connector: McpConnector }) {
  const queryClient = useQueryClient()
  const ids = { title: useId(), useFor: useId(), description: useId(), url: useId() }
  const [form, setForm] = useState<DetailsForm>(() => formOf(connector))
  // Adjusted while rendering, as React advises for state that follows a prop:
  // a change of how it connects saves new headers, which a later save must send.
  const [followed, setFollowed] = useState(connector)
  if (savedDetails(followed) !== savedDetails(connector)) {
    setFollowed(connector)
    setForm(rebased(form, followed, connector))
  }
  const [problem, setProblem] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const dirty = !sameForm(form, connector)
  const save = useMutation({
    mutationFn: () =>
      updateMcpConnector(connector.key, {
        title: form.title.trim(),
        url: form.url.trim(),
        description: form.description.trim(),
        use_for: form.useFor.trim(),
        headers: editedHeaders(form.headers),
      }),
    onMutate: () => {
      setProblem(null)
      setSaved(false)
    },
    onSuccess: (row) => {
      if (row) setForm(formOf(row))
      setSaved(true)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) => setProblem(mcpErrorMessage(cause, 'OpenAlgo could not save the changes.')),
  })
  const submit = () => {
    const title = form.title.trim()
    const found = !title
      ? 'Enter a name for the connector.'
      : title.length > MAX_TITLE
        ? `Keep the name under ${MAX_TITLE} characters.`
        : (connectorUrlProblem(form.url) ?? headerRowsProblem(form.headers))
    if (found) setProblem(found)
    else save.mutate()
  }
  const update = (patch: Partial<DetailsForm>) => {
    setSaved(false)
    setForm({ ...form, ...patch })
  }
  return (
    <form
      className="space-y-4 rounded-md border border-line px-4 py-3"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <div className="space-y-1">
        <Label htmlFor={ids.title}>Name</Label>
        <Input
          id={ids.title}
          value={form.title}
          maxLength={MAX_TITLE}
          autoComplete="off"
          onChange={(event) => update({ title: event.target.value })}
        />
        <p className="text-xs text-muted-foreground">
          The agent calls it <span className="font-mono">{connector.key}</span>, which never
          changes.
        </p>
      </div>
      <div className="space-y-1">
        <Label htmlFor={ids.useFor}>Describe when to use it</Label>
        <Input
          id={ids.useFor}
          value={form.useFor}
          autoComplete="off"
          onChange={(event) => update({ useFor: event.target.value })}
        />
        <p className="text-xs text-muted-foreground">
          One sentence the agent reads to decide when to reach for it.
        </p>
      </div>
      <div className="space-y-1">
        <Label htmlFor={ids.description}>What it offers (optional)</Label>
        <Textarea
          id={ids.description}
          rows={2}
          value={form.description}
          onChange={(event) => update({ description: event.target.value })}
        />
      </div>
      <div className="space-y-1">
        <Label htmlFor={ids.url}>Server address</Label>
        <Input
          id={ids.url}
          value={form.url}
          spellCheck={false}
          autoComplete="off"
          className="font-mono text-xs"
          onChange={(event) => update({ url: event.target.value })}
        />
      </div>
      <div className="space-y-2">
        <p className="text-sm font-medium">Headers</p>
        <p className="text-xs text-muted-foreground">
          Sent with every call. Values are stored encrypted and never shown again.
        </p>
        <McpHeaderRows
          rows={form.headers}
          disabled={save.isPending}
          onChange={(headers) => update({ headers })}
        />
      </div>
      {dirty ? (
        <p className="text-xs text-muted-foreground">
          Saving switches it off until a test passes with the new settings.
          {form.url.trim() !== connector.url && connector.auth_method === 'oauth'
            ? ' A new address needs a new sign-in.'
            : ''}
        </p>
      ) : null}
      {problem ? (
        <p role="alert" className="text-sm text-loss">
          {problem}
        </p>
      ) : null}
      {saved && !dirty ? (
        <p className="text-xs text-muted-foreground">
          Saved. Test the connection on the Overview tab, then switch it on.
        </p>
      ) : null}
      <Button type="submit" size="sm" disabled={!dirty || save.isPending}>
        {save.isPending ? 'Saving' : 'Save changes'}
      </Button>
    </form>
  )
}

function ModuleKey({ connector }: { connector: McpConnector }) {
  const queryClient = useQueryClient()
  const inputId = useId()
  const inputRef = useRef<HTMLInputElement>(null)
  const [typed, setTyped] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const patch = useMutation({
    mutationFn: (body: McpConnectorPatch) => patchMcpConnector(connector.key, body),
    onMutate: () => setError(null),
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not save the key for ${connector.title}.`)),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
  })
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
    patch.mutate({ header_value: value })
  }
  return (
    <div className="space-y-2 px-4 py-3">
      <Label htmlFor={inputId} className="text-sm">
        {auth.label}
        {connector.title ? (
          <span className="text-muted-foreground"> for {connector.title}</span>
        ) : null}
      </Label>
      {auth.help ? <p className="text-xs text-muted-foreground">{auth.help}</p> : null}
      <p className="text-xs text-muted-foreground">
        {saved
          ? `Saved${saved.fingerprint ? ` (${saved.fingerprint})` : ''}. OpenAlgo never shows it again. Saving a new one tests the connection first.`
          : 'Stored encrypted and never shown again. Saving it tests the connection first.'}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          ref={inputRef}
          id={inputId}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          placeholder={saved ? 'Leave blank to keep the saved value' : auth.header_name}
          disabled={patch.isPending}
          onChange={(event) => setTyped(event.target.value.trim() !== '')}
          className="min-w-0 flex-1 font-mono text-xs"
        />
        <Button type="button" size="sm" disabled={!typed || patch.isPending} onClick={saveKey}>
          {saved ? 'Replace' : 'Save'}
        </Button>
        {saved ? (
          <Button
            type="button"
            size="sm"
            variant="danger-outline"
            disabled={patch.isPending}
            onClick={() => patch.mutate({ header_value: null })}
          >
            Remove
          </Button>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-loss">
          {error}
        </p>
      ) : null}
    </div>
  )
}

/** The Configuration tab: how it signs in, and for one the trader added, its details. */
export function McpConfiguration({ servers, signIn }: { servers: McpConnector[]; signIn: SignIn }) {
  const custom = servers.length === 1 && servers[0]?.source === 'custom' ? servers[0] : null
  const viewed = servers.filter((server) => server.has_views || !server.show_views)
  const views =
    viewed.length > 0 ? (
      <div className="divide-y divide-border rounded-md border border-line">
        {viewed.map((server) => (
          <McpViewsSwitch key={server.key} connector={server} />
        ))}
      </div>
    ) : null
  if (custom) {
    return (
      <div className="space-y-6">
        <ConnectsSection connector={custom} signIn={signIn} />
        {views}
        <DetailsRows key={custom.url} connector={custom} />
      </div>
    )
  }
  const keyed = servers.filter((server) => server.auth.type === 'header')
  if (keyed.length === 0) {
    return (
      <div className="space-y-6">
        <p className="rounded-md border border-line px-4 py-3 text-sm text-muted-foreground">
          Nothing to set up: it needs no key, and its address and tools are fixed by its review.
        </p>
        {views}
      </div>
    )
  }
  return (
    <div className="space-y-6">
      <div className="divide-y divide-border rounded-md border border-line">
        {keyed.map((server) => (
          <ModuleKey key={server.key} connector={server} />
        ))}
      </div>
      {views}
    </div>
  )
}

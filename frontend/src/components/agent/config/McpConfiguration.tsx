import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useId, useRef, useState } from 'react'
import {
  changeMcpSignIn,
  type McpConnector,
  type McpConnectorPatch,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
  updateMcpConnector,
} from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { McpSignInSection, type useMcpSignIn } from './McpSignIn'
import {
  McpSignInMethodFields,
  METHOD_LABEL,
  ownClientOf,
  type SignInDraft,
  signInDraftProblem,
} from './McpSignInMethod'
import { composedValue, type HeaderDraft, headerRowsProblem, headersFromSaved } from './mcpHeaders'
import { connectorUrlProblem } from './mcpPaste'

type SignIn = ReturnType<typeof useMcpSignIn>

const MAX_TITLE = 80

function Row({
  label,
  value,
  control,
  children,
}: {
  label: string
  value?: ReactNode
  control?: ReactNode
  children?: ReactNode
}) {
  return (
    <div className="space-y-3 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm">{label}</p>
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

/** The sign-in method, changed only once the new way answers. */
function SignInMethodRow({ connector, signIn }: { connector: McpConnector; signIn: SignIn }) {
  const queryClient = useQueryClient()
  const method = connector.auth_method ?? 'none'
  const [draft, setDraft] = useState<SignInDraft | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const change = useMutation({
    mutationFn: (next: SignInDraft) => {
      const client = ownClientOf(next)
      return changeMcpSignIn(connector.key, {
        auth_method: next.method,
        ...(next.method === 'oauth' ? {} : { headers: editedHeaders(next.headers) }),
        ...(client ? { client } : {}),
      })
    },
    onMutate: () => setProblem(null),
    onSuccess: () => {
      setDraft(null)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not change the sign-in method.')),
  })
  const open = () =>
    setDraft({
      method,
      client: 'register',
      clientId: '',
      clientSecret: '',
      headers: headersFromSaved(connector.headers),
    })
  const save = () => {
    if (!draft) return
    const found = signInDraftProblem(draft) ?? headerRowsProblem(draft.headers)
    if (found) setProblem(found)
    else change.mutate(draft)
  }
  return (
    <Row
      label="Sign-in method"
      value={METHOD_LABEL[method]}
      control={
        draft ? null : (
          <Button type="button" size="sm" variant="outline" onClick={open}>
            Change
          </Button>
        )
      }
    >
      {method === 'oauth' && !draft ? (
        <McpSignInSection connector={connector} signIn={signIn} />
      ) : null}
      {draft ? (
        <div className="space-y-3 rounded-md border border-border p-3">
          <McpSignInMethodFields
            draft={draft}
            update={(patch) => setDraft({ ...draft, ...patch })}
            host={connector.host}
            registration
            disabled={change.isPending}
          />
          <p className="text-xs text-muted-foreground">
            OpenAlgo tests the new way first and keeps the current one if the server refuses it.
            Changing to a sign-in leaves the connector needing you to sign in.
          </p>
          {problem ? (
            <p role="alert" className="text-sm text-destructive">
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
              onClick={() => {
                setDraft(null)
                setProblem(null)
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
    </Row>
  )
}

interface DetailsForm {
  title: string
  useFor: string
  description: string
  url: string
}

function formOf(connector: McpConnector): DetailsForm {
  return {
    title: connector.title,
    useFor: connector.use_for,
    description: connector.description,
    url: connector.url,
  }
}

/** Name, when to use it, what it offers and its address. A change switches it off until tested. */
function DetailsRows({ connector }: { connector: McpConnector }) {
  const queryClient = useQueryClient()
  const ids = { title: useId(), useFor: useId(), description: useId(), url: useId() }
  const [form, setForm] = useState<DetailsForm>(() => formOf(connector))
  const [problem, setProblem] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const dirty = JSON.stringify(form) !== JSON.stringify(formOf(connector))
  const save = useMutation({
    mutationFn: () =>
      updateMcpConnector(connector.key, {
        title: form.title.trim(),
        url: form.url.trim(),
        description: form.description.trim(),
        use_for: form.useFor.trim(),
        headers: Object.fromEntries(connector.headers.map((header) => [header.name, true])),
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
    if (!title) setProblem('Enter a name for the connector.')
    else if (title.length > MAX_TITLE) setProblem(`Keep the name under ${MAX_TITLE} characters.`)
    else {
      const urlProblem = connectorUrlProblem(form.url)
      if (urlProblem) setProblem(urlProblem)
      else save.mutate()
    }
  }
  const update = (patch: Partial<DetailsForm>) => {
    setSaved(false)
    setForm({ ...form, ...patch })
  }
  return (
    <form
      className="space-y-4 px-4 py-3"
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
      {dirty ? (
        <p className="text-xs text-muted-foreground">
          Saving switches it off until a test passes with the new settings.
        </p>
      ) : null}
      {problem ? (
        <p role="alert" className="text-sm text-destructive">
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
            variant="ghost"
            disabled={patch.isPending}
            onClick={() => patch.mutate({ header_value: null })}
          >
            Remove
          </Button>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  )
}

/** The Configuration tab: how it signs in, and for one the trader added, its details. */
export function McpConfiguration({ servers, signIn }: { servers: McpConnector[]; signIn: SignIn }) {
  const custom = servers.length === 1 && servers[0]?.source === 'custom' ? servers[0] : null
  if (custom) {
    return (
      <div className="divide-y divide-border rounded-lg border border-border">
        <SignInMethodRow connector={custom} signIn={signIn} />
        <DetailsRows key={custom.url} connector={custom} />
      </div>
    )
  }
  const keyed = servers.filter((server) => server.auth.type === 'header')
  if (keyed.length === 0) {
    return (
      <p className="rounded-lg border border-border px-4 py-3 text-sm text-muted-foreground">
        Nothing to set up: it needs no key, and its address and tools are fixed by its review.
      </p>
    )
  }
  return (
    <div className="divide-y divide-border rounded-lg border border-border">
      {keyed.map((server) => (
        <ModuleKey key={server.key} connector={server} />
      ))}
    </div>
  )
}

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useId, useRef, useState } from 'react'
import {
  createMcpConnector,
  getMcpConnectors,
  MCP_KEY_PATTERN,
  type McpConnector,
  type McpConnectorCheck,
  type McpConnectorTool,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
  testMcpConnector,
  updateMcpConnector,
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { McpHeaderRows } from './McpHeaderRows'
import { McpToolTrust } from './McpTools'
import {
  composedValue,
  type HeaderDraft,
  headerRowsProblem,
  headersAfterSave,
  headersFromPaste,
  headersFromSaved,
} from './mcpHeaders'
import {
  connectorUrlProblem,
  type PastedConnector,
  readMcpPaste,
  type SkippedServer,
  uniqueConnectorKey,
} from './mcpPaste'

const MAX_TITLE = 80

interface FormState {
  title: string
  url: string
  description: string
  useFor: string
  headers: HeaderDraft[]
  /** The name a paste gave the server, which the key is made from in place of the title. */
  keyFrom: string | null
}

function emptyForm(): FormState {
  return { title: '', url: '', description: '', useFor: '', headers: [], keyFrom: null }
}

function formFrom(connector: McpConnector): FormState {
  return {
    title: connector.title,
    url: connector.url,
    description: connector.description,
    useFor: connector.use_for,
    headers: headersFromSaved(connector.headers),
    keyFrom: null,
  }
}

/** What a save would change; equal snapshots mean the saved record is what the form shows. */
function snapshot(form: FormState): string {
  return JSON.stringify([
    form.title.trim(),
    form.url.trim(),
    form.description.trim(),
    form.useFor.trim(),
    form.headers
      .filter((row) => row.name.trim() || row.value.trim())
      .map((row) => [row.name.trim().toLowerCase(), row.saved, row.value.trim() !== '']),
  ])
}

function formProblem(form: FormState, key: string): string | null {
  const title = form.title.trim()
  if (!title) return 'Enter a name for the connector.'
  if (title.length > MAX_TITLE) return `Keep the name under ${MAX_TITLE} characters.`
  if (!MCP_KEY_PATTERN.test(key)) return 'Give the connector a name that starts with a letter.'
  return connectorUrlProblem(form.url) ?? headerRowsProblem(form.headers)
}

function namedRows(rows: HeaderDraft[]): HeaderDraft[] {
  return rows.filter((row) => row.name.trim())
}

function newHeaderValues(rows: HeaderDraft[]): Record<string, string> {
  return Object.fromEntries(namedRows(rows).map((row) => [row.name.trim(), composedValue(row)]))
}

function editedHeaderValues(rows: HeaderDraft[]): Record<string, string | true> {
  return Object.fromEntries(
    namedRows(rows).map((row) => {
      const value = composedValue(row)
      return [row.name.trim(), value === '' && row.saved ? true : value]
    })
  )
}

function PasteBox({ onFill }: { onFill: (connector: PastedConnector) => void }) {
  const id = useId()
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
    <div className="space-y-2 rounded-md border border-border p-3">
      <Label htmlFor={id} className="text-sm font-medium">
        Paste a connector
      </Label>
      <p className="text-xs text-muted-foreground">
        The server's https address, a claude mcp add line, an mcpServers block or a vendor's
        connector.json. The paste box is cleared as soon as it is read, and header values are sent
        only when you save.
      </p>
      <Textarea
        ref={pasteRef}
        id={id}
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
  )
}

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

function testStateSentence(connector: McpConnector | undefined): string {
  if (!connector) return 'Saved off until tested.'
  if (connector.test_current)
    return 'The last test passed. Switch it on from its row when you are ready.'
  if (connector.last_test_ok === false && connector.last_test_message)
    return connector.last_test_message
  return 'Saved off until tested.'
}

function ConnectorFields({
  form,
  update,
  agentKey,
  keyFixed,
  disabled,
}: {
  form: FormState
  update: (patch: Partial<FormState>) => void
  agentKey: string
  keyFixed: boolean
  disabled: boolean
}) {
  const titleId = useId()
  const urlId = useId()
  const descriptionId = useId()
  const useForId = useId()
  const urlProblem = form.url.trim() ? connectorUrlProblem(form.url) : null

  return (
    <>
      <div className="space-y-1">
        <Label htmlFor={titleId}>Name</Label>
        <Input
          id={titleId}
          value={form.title}
          maxLength={MAX_TITLE}
          autoComplete="off"
          onChange={(event) => update({ title: event.target.value })}
        />
        {MCP_KEY_PATTERN.test(agentKey) ? (
          <p className="text-xs text-muted-foreground">
            The agent calls it <span className="font-mono">{agentKey}</span>
            {keyFixed ? '.' : ', and that cannot change after you save.'}
          </p>
        ) : null}
      </div>

      <div className="space-y-1">
        <Label htmlFor={urlId}>Server address</Label>
        <Input
          id={urlId}
          value={form.url}
          placeholder="https://mcp.example.com/mcp"
          spellCheck={false}
          autoComplete="off"
          className="font-mono text-xs"
          onChange={(event) => update({ url: event.target.value })}
        />
        {urlProblem ? <p className="text-xs text-destructive">{urlProblem}</p> : null}
      </div>

      <div className="space-y-1">
        <Label htmlFor={descriptionId}>What it offers (optional)</Label>
        <Textarea
          id={descriptionId}
          rows={2}
          value={form.description}
          onChange={(event) => update({ description: event.target.value })}
        />
      </div>

      <div className="space-y-1">
        <Label htmlFor={useForId}>When the agent should use it (optional)</Label>
        <Input
          id={useForId}
          value={form.useFor}
          autoComplete="off"
          onChange={(event) => update({ useFor: event.target.value })}
        />
      </div>

      <div className="space-y-2">
        <p className="text-sm font-medium">Headers</p>
        <p className="text-xs text-muted-foreground">
          For a server that needs a key. Values are stored encrypted and never shown again.
        </p>
        <McpHeaderRows
          rows={form.headers}
          disabled={disabled}
          onChange={(headers) => update({ headers })}
        />
      </div>
    </>
  )
}

function TrustTools({
  connector,
  title,
  checkTools,
  suggestedRead,
}: {
  connector: McpConnector
  title: string
  checkTools: McpConnectorTool[] | undefined
  suggestedRead: string[]
}) {
  const queryClient = useQueryClient()
  const [problem, setProblem] = useState<string | null>(null)
  const trust = useMutation({
    mutationFn: (trusted: string[]) => patchMcpConnector(connector.key, { trusted_tools: trusted }),
    onMutate: () => setProblem(null),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not save which tools you trust.')),
  })
  const tools = connector.tools.length > 0 ? connector.tools : (checkTools ?? [])
  const trusted = trust.isPending && trust.variables ? trust.variables : connector.trusted_tools

  return (
    <>
      <McpToolTrust
        title={title}
        tools={tools}
        trusted={trusted}
        suggestedRead={suggestedRead}
        disabled={trust.isPending}
        onChange={(next) => trust.mutate(next)}
      />
      {problem ? <p className="text-xs text-destructive">{problem}</p> : null}
    </>
  )
}

function TestSection({
  sentence,
  testing,
  disabled,
  onTest,
  check,
  children,
}: {
  sentence: string
  testing: boolean
  disabled: boolean
  onTest: () => void
  check: McpConnectorCheck | null
  children: ReactNode
}) {
  return (
    <section aria-label="Test" className="space-y-3 border-t border-border pt-4">
      <p className="text-sm">{sentence}</p>
      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={onTest}>
        {testing ? 'Testing' : 'Test'}
      </Button>
      {testing ? (
        <p className="text-xs text-muted-foreground">
          A slow server can take up to half a minute to answer.
        </p>
      ) : null}
      {check ? <CheckResult check={check} /> : null}
      {children}
    </section>
  )
}

function saveLabel(saving: boolean, saved: boolean): string {
  if (saving) return 'Saving'
  return saved ? 'Save changes' : 'Save'
}

/** The form, and saving it: a save clears the typed header values and fixes the key. */
function useConnectorDraft({
  connector,
  takenKeys,
  onStart,
  onProblem,
}: {
  connector: McpConnector | undefined
  takenKeys: string[]
  onStart: () => void
  onProblem: (problem: string) => void
}) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState<FormState>(() => (connector ? formFrom(connector) : emptyForm()))
  const [savedKey, setSavedKey] = useState<string | null>(connector?.key ?? null)
  const [savedSnapshot, setSavedSnapshot] = useState<string | null>(() =>
    connector ? snapshot(formFrom(connector)) : null
  )
  const key = savedKey ?? uniqueConnectorKey(form.keyFrom ?? form.title, takenKeys)
  const dirty = savedSnapshot === null || snapshot(form) !== savedSnapshot

  const save = useMutation({
    mutationFn: async ({ current, target }: { current: FormState; target: string }) => {
      const common = {
        title: current.title.trim(),
        url: current.url.trim(),
        description: current.description.trim(),
        use_for: current.useFor.trim(),
      }
      if (savedKey) {
        return updateMcpConnector(savedKey, {
          ...common,
          headers: editedHeaderValues(current.headers),
        })
      }
      return createMcpConnector({
        key: target,
        ...common,
        headers: newHeaderValues(current.headers),
      })
    },
    onMutate: onStart,
    onSuccess: (row, { current, target }) => {
      const cleared: FormState = {
        ...current,
        headers: headersAfterSave(current.headers, row?.headers),
      }
      setForm(cleared)
      setSavedSnapshot(snapshot(cleared))
      setSavedKey(row?.key ?? target)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      onProblem(mcpErrorMessage(cause, 'OpenAlgo could not save the connector. Try again.')),
  })

  const submit = () => {
    const found = formProblem(form, key)
    if (found) onProblem(found)
    else save.mutate({ current: form, target: key })
  }

  return {
    form,
    update: (patch: Partial<FormState>) => setForm((previous) => ({ ...previous, ...patch })),
    replace: setForm,
    savedKey,
    key,
    dirty,
    saving: save.isPending,
    submit,
  }
}

export interface McpConnectorDialogProps {
  /** The custom connector to edit; omitted to add one. */
  connector?: McpConnector
  /** Keys already in use: every row in the listing. */
  takenKeys: string[]
  onClose: () => void
}

/** Add or edit a custom connector: save it off, test it, then choose which tools run without asking. */
export function McpConnectorDialog({ connector, takenKeys, onClose }: McpConnectorDialogProps) {
  const queryClient = useQueryClient()
  const [suggestedRead, setSuggestedRead] = useState<string[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  const [check, setCheck] = useState<McpConnectorCheck | null>(null)
  const startAction = () => {
    setProblem(null)
    setCheck(null)
  }
  const draft = useConnectorDraft({
    connector,
    takenKeys,
    onStart: startAction,
    onProblem: setProblem,
  })
  const { form, savedKey, dirty } = draft

  const listing = useQuery({ queryKey: mcpQueryKeys.list(), queryFn: getMcpConnectors })
  const live = listing.data?.servers.find((row) => row.key === savedKey)

  const test = useMutation({
    mutationFn: (target: string) => testMcpConnector(target),
    onMutate: startAction,
    onSuccess: (results, target) => {
      setCheck(results.find((result) => result.key === target) ?? null)
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
    onError: (cause) =>
      setProblem(mcpErrorMessage(cause, 'OpenAlgo could not run the test. Try again.')),
  })

  const busy = draft.saving || test.isPending

  const fill = (pasted: PastedConnector) => {
    draft.replace({
      title: pasted.title,
      url: pasted.url,
      description: pasted.description,
      useFor: pasted.useFor,
      headers: headersFromPaste(pasted.headers),
      keyFrom: pasted.name,
    })
    setSuggestedRead(pasted.suggestedRead)
    setProblem(null)
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{connector ? `Edit ${connector.title}` : 'Add a connector'}</DialogTitle>
          <DialogDescription>
            A connector is saved off. Test it, choose which of its tools may run without asking you,
            then switch it on from its row.
          </DialogDescription>
        </DialogHeader>

        {savedKey ? null : <PasteBox onFill={fill} />}

        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault()
            draft.submit()
          }}
        >
          <ConnectorFields
            form={form}
            update={draft.update}
            agentKey={draft.key}
            keyFixed={savedKey !== null}
            disabled={busy}
          />

          {problem ? (
            <Alert variant="destructive">
              <AlertDescription>{problem}</AlertDescription>
            </Alert>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {dirty ? 'Cancel' : 'Done'}
            </Button>
            <Button type="submit" disabled={busy || !dirty}>
              {saveLabel(draft.saving, savedKey !== null)}
            </Button>
          </DialogFooter>
        </form>

        {savedKey ? (
          <TestSection
            sentence={
              dirty
                ? 'You changed the connector. Save it, then test it again.'
                : testStateSentence(live)
            }
            testing={test.isPending}
            disabled={busy || dirty}
            onTest={() => test.mutate(savedKey)}
            check={check}
          >
            {live?.test_current && !dirty ? (
              <TrustTools
                connector={live}
                title={form.title.trim() || savedKey}
                checkTools={check?.tools}
                suggestedRead={suggestedRead}
              />
            ) : null}
          </TestSection>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

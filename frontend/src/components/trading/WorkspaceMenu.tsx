import { parseWorkspaceDocument, type WorkspaceDocument } from 'openalgo-charts/workspace'
import { useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import type { ChartWorkspaceCatalogState } from '@/hooks/useChartWorkspaceCatalog'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { FRAMED_SELECT, SelectFrame } from './shell/SelectFrame'
import { TickBox } from './TickBox'
import { Tip } from './Tip'
import { TB_BTN, TB_LABEL_WIDE } from './toolbarStyles'

interface Props extends ChartWorkspaceCatalogState {
  activeId: string | null
  transitionPending?: boolean
  cancelOpening?(): void
  status?: string
  save(): Promise<void>
  saveAs(name: string): Promise<WorkspaceDocument>
  create(name: string): Promise<WorkspaceDocument>
  openWorkspace(document: WorkspaceDocument): Promise<unknown>
  importWorkspace(document: WorkspaceDocument): Promise<WorkspaceDocument>
  onRemoved(id: string): void
}
interface Result {
  message: string
  select?: string
  clearName?: boolean
}

/** A section of the dialog: full-width hairline above, the dialog's 20px inset inside. */
const SECTION = 'grid gap-2 border-t border-line px-5 py-4 [--tw-border-style:var(--rule-style)]'
/** A field label on a calm form. */
const FIELD_LABEL = 'text-sm font-medium text-foreground'
/** A native select drawn as the app's select trigger, inside a SelectFrame that draws the chevron. */
const SELECT = cn(
  'h-8 min-w-0 rounded-md border border-edge bg-raised pl-[9px] text-sm text-foreground outline-none focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 max-md:h-11',
  FRAMED_SELECT
)

export function WorkspaceMenu({
  catalog,
  loading,
  pending,
  error,
  run,
  reload,
  activeId,
  transitionPending = false,
  cancelOpening,
  status,
  save,
  saveAs,
  create,
  openWorkspace,
  importWorkspace,
  onRemoved,
}: Props) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [savedName, setSavedName] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  /** Deleting waits for a second, explicit press: a saved workspace is not in any undo history. */
  const [confirmDelete, setConfirmDelete] = useState(false)
  const action = useRef(0)
  const inFlight = useRef(false)
  const selected = catalog?.workspaces.find((item) => item.id === selectedId)
  const active = catalog?.workspaces.find((item) => item.id === activeId)
  const disabled = loading || pending || busy || transitionPending
  useEffect(
    () => () => {
      action.current++
    },
    []
  )
  useEffect(() => {
    setSavedName(selected?.name ?? '')
  }, [selected?.name])
  // The question belongs to the workspace it was asked about: choosing another
  // one withdraws it. Done while rendering, so the question is never drawn
  // under the next workspace's name for a frame.
  const [askedAbout, setAskedAbout] = useState(selected?.id)
  if (selected?.id !== askedAbout) {
    setAskedAbout(selected?.id)
    setConfirmDelete(false)
  }

  async function perform(operation: () => Promise<Result>) {
    if (disabled || inFlight.current) return
    const token = ++action.current
    inFlight.current = true
    setBusy(true)
    setFailure(null)
    setMessage('')
    try {
      const result = await operation()
      if (token !== action.current) return
      setMessage(result.message)
      if (result.select !== undefined) setSelectedId(result.select)
      if (result.clearName) setName('')
    } catch (cause) {
      if (token === action.current)
        setFailure(cause instanceof Error ? cause.message : String(cause))
    } finally {
      if (token === action.current) {
        inFlight.current = false
        setBusy(false)
      }
    }
  }
  const openSaved = (document: WorkspaceDocument) =>
    perform(async () => {
      await openWorkspace(document)
      return { message: 'Workspace opened', select: document.id }
    })

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Tip
        tip={{
          title: active ? `Workspace: ${active.name}` : 'Workspaces',
          sub: 'Save or open a complete chart grid',
        }}
      >
        <DialogTrigger asChild>
          <button type="button" data-workspace-control className={TB_BTN} aria-label="Workspaces">
            <ChromeIcon id="folder" />
            <span className={TB_LABEL_WIDE}>Workspaces</span>
          </button>
        </DialogTrigger>
      </Tip>
      <DialogContent
        data-workspace-control
        className="max-h-[90dvh] gap-0 overflow-y-auto p-0 sm:max-w-xl"
        style={{ maxWidth: 'min(36rem, calc(100vw - 2rem))' }}
      >
        <DialogHeader className="pt-4 pr-14 pb-4 pl-5">
          <DialogTitle>Chart workspaces</DialogTitle>
          <DialogDescription>
            Save the complete chart grid for your account in this browser. Export a workspace to
            share its chart configuration.
          </DialogDescription>
        </DialogHeader>
        <div className={SECTION}>
          <p className="text-sm text-text-2">
            {active ? `Current: ${active.name}` : 'Current: unnamed workspace'}
            {status ? ` (${status})` : ''}
          </p>
          {(failure || error) && (
            <p role="alert" className="text-sm text-loss">
              {failure || error}
            </p>
          )}
          {message && <output className="text-sm text-text-2">{message}</output>}
          {loading && <p className="text-sm text-text-2">Loading workspaces...</p>}
          {transitionPending && cancelOpening && (
            <Button variant="outline" className="justify-self-start" onClick={cancelOpening}>
              Cancel workspace loading
            </Button>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-sm text-foreground">
              <TickBox
                label="Autosave chart changes"
                checked={catalog?.autosave === true}
                disabled={disabled}
                onChange={(enabled) =>
                  void perform(async () => {
                    await run((repository) => repository.setAutosave(enabled))
                    return { message: enabled ? 'Autosave enabled' : 'Autosave disabled' }
                  })
                }
              />
              Autosave chart changes
            </label>
            <div className="flex flex-wrap gap-2">
              <Button
                disabled={disabled || !active}
                onClick={() =>
                  void perform(async () => {
                    await save()
                    return { message: 'Workspace saved' }
                  })
                }
              >
                Save
              </Button>
              <Button
                variant="outline"
                disabled={disabled}
                onClick={() =>
                  void perform(async () => {
                    await reload()
                    return { message: 'Workspace list refreshed' }
                  })
                }
              >
                Refresh
              </Button>
            </div>
          </div>
        </div>
        <div className={SECTION}>
          <label htmlFor={`${id}-name`} className={FIELD_LABEL}>
            Workspace name
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id={`${id}-name`}
              maxLength={120}
              value={name}
              className="min-w-40 flex-1"
              onChange={(event) => setName(event.target.value)}
            />
            <Button
              disabled={disabled || !name.trim()}
              onClick={() =>
                void perform(async () => {
                  const saved = await saveAs(name.trim())
                  return { message: 'Workspace saved', select: saved.id, clearName: true }
                })
              }
            >
              Save as
            </Button>
            <Button
              variant="outline"
              disabled={disabled || !name.trim()}
              onClick={() =>
                void perform(async () => {
                  const saved = await create(name.trim())
                  return { message: 'New workspace opened', select: saved.id, clearName: true }
                })
              }
            >
              New workspace
            </Button>
          </div>
        </div>
        <div className={SECTION}>
          <label htmlFor={`${id}-saved`} className={FIELD_LABEL}>
            Saved workspace
          </label>
          <SelectFrame>
            <select
              id={`${id}-saved`}
              value={selected?.id ?? ''}
              disabled={disabled}
              onChange={(event) => setSelectedId(event.target.value)}
              className={SELECT}
            >
              <option value="">Choose a workspace</option>
              {catalog?.workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </SelectFrame>
          {catalog?.workspaces.length === 0 && (
            <p className="text-sm text-text-2">No saved workspaces</p>
          )}
          {selected && (
            <>
              <div className="flex flex-wrap gap-2">
                <Button disabled={disabled} onClick={() => void openSaved(selected)}>
                  Open
                </Button>
                <Button
                  variant="outline"
                  disabled={disabled}
                  onClick={() =>
                    void perform(async () => {
                      const copy = await run((repository) =>
                        repository.duplicate('workspace', selected.id, `${selected.name} copy`)
                      )
                      return { message: 'Workspace duplicated', select: copy.id }
                    })
                  }
                >
                  Duplicate
                </Button>
                <Button
                  variant="outline"
                  disabled={disabled}
                  onClick={() =>
                    void perform(async () => {
                      const text = await run((repository) =>
                        repository.exportDocument('workspace', selected.id)
                      )
                      const url = URL.createObjectURL(
                        new Blob([text], { type: 'application/json' })
                      )
                      try {
                        const anchor = document.createElement('a')
                        anchor.href = url
                        anchor.download = 'chart-workspace.json'
                        anchor.click()
                      } finally {
                        URL.revokeObjectURL(url)
                      }
                      return { message: 'Workspace exported' }
                    })
                  }
                >
                  Export JSON
                </Button>
                <Button
                  variant="danger-outline"
                  disabled={disabled || confirmDelete}
                  onClick={() => setConfirmDelete(true)}
                >
                  Delete
                </Button>
              </div>
              {confirmDelete && (
                <div
                  role="alertdialog"
                  aria-label="Delete workspace"
                  className="grid gap-3 rounded-md border border-loss/40 bg-loss-soft p-3"
                >
                  <p className="text-sm text-foreground">
                    Delete the saved workspace {selected.name}?
                    {selected.id === activeId
                      ? ' It is open now: the charts on screen stay, as an unnamed workspace.'
                      : ''}{' '}
                    This cannot be undone.
                  </p>
                  <div className="flex flex-wrap justify-end gap-2 max-sm:flex-col-reverse max-sm:items-stretch">
                    <Button variant="outline" onClick={() => setConfirmDelete(false)}>
                      Keep workspace
                    </Button>
                    <Button
                      variant="destructive"
                      disabled={disabled}
                      onClick={() =>
                        void perform(async () => {
                          await run((repository) => repository.remove('workspace', selected.id))
                          onRemoved(selected.id)
                          setConfirmDelete(false)
                          return {
                            message:
                              'Saved workspace deleted; the displayed charts are still available',
                            select: '',
                          }
                        })
                      }
                    >
                      Delete workspace
                    </Button>
                  </div>
                </div>
              )}
              <label htmlFor={`${id}-rename`} className={cn(FIELD_LABEL, 'pt-2')}>
                Saved workspace name
              </label>
              <div className="flex gap-2">
                <Input
                  id={`${id}-rename`}
                  maxLength={120}
                  value={savedName}
                  onChange={(event) => setSavedName(event.target.value)}
                />
                <Button
                  variant="outline"
                  disabled={disabled || !savedName.trim()}
                  onClick={() =>
                    void perform(async () => {
                      await run((repository) =>
                        repository.rename('workspace', selected.id, savedName.trim())
                      )
                      return { message: 'Workspace renamed' }
                    })
                  }
                >
                  Rename
                </Button>
              </div>
            </>
          )}
        </div>
        {!!catalog?.recentWorkspaceIds.length && (
          <div className={cn(SECTION, 'gap-1')}>
            <p className={FIELD_LABEL}>Recent workspaces</p>
            {catalog.recentWorkspaceIds.map((key) => {
              const document = catalog.workspaces.find((item) => item.id === key)
              return document ? (
                <Button
                  key={key}
                  variant="ghost"
                  size="sm"
                  className="justify-start px-2 text-sm font-normal"
                  disabled={disabled}
                  onClick={() => void openSaved(document)}
                >
                  {document.name}
                </Button>
              ) : null
            })}
          </div>
        )}
        <div className={cn(SECTION, 'pb-5')}>
          <label htmlFor={`${id}-import`} className={FIELD_LABEL}>
            Import workspace JSON
          </label>
          <Input
            id={`${id}-import`}
            type="file"
            accept=".json,application/json"
            disabled={disabled}
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (!file) return
              void perform(async () => {
                if (file.size > 5 * 1024 * 1024)
                  throw new Error('Workspace file size must be at most 5 MB')
                const document = parseWorkspaceDocument(await file.text())
                const saved = await importWorkspace(document)
                return { message: 'Workspace imported and opened', select: saved.id }
              })
            }}
          />
        </div>
      </DialogContent>
    </Dialog>
  )
}

import { parseIndicatorTemplate } from 'openalgo-charts/workspace'
import { useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import type { ChartWorkspaceCatalogState } from '@/hooks/useChartWorkspaceCatalog'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { TradingTerminal } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { SelectCaret } from './dialogs/DialogParts'
import { RULE, TOUCH_BUTTON } from './dialogs/dialogLook'
import { Tip } from './Tip'
import { TB_BTN, TB_LABEL_WIDE } from './toolbarStyles'

export type IndicatorTemplateTarget = Pick<
  TradingTerminal,
  'captureIndicatorTemplate' | 'applyIndicatorTemplate'
>
interface Props extends ChartWorkspaceCatalogState {
  target(): IndicatorTemplateTarget | null
}
interface ActionResult {
  message: string
  select?: string
  clearName?: boolean
}

/** One template picker for the workspace; resolve focus when the action begins. */
export function IndicatorTemplates({
  catalog,
  loading,
  pending,
  error,
  run,
  reload,
  target,
}: Props) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [savedName, setSavedName] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  /**
   * Deleting waits for a second, explicit press: a template is not in any undo
   * history. The question belongs to the template it was asked about, so it is
   * held as that template's id and lapses when another one is selected.
   */
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)
  const alive = useRef(true)
  const inFlight = useRef(false)
  const selected = catalog?.templates.find((item) => item.id === selectedId)
  const confirmDelete = selected !== undefined && confirmDeleteId === selected.id
  const disabled = loading || pending || busy

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => {
    setSavedName(selected?.name ?? '')
  }, [selected?.name])

  async function perform(action: () => Promise<ActionResult>) {
    if (inFlight.current || disabled) return
    inFlight.current = true
    setBusy(true)
    setFailure(null)
    setMessage('')
    try {
      const result = await action()
      if (!alive.current) return
      setMessage(result.message)
      if (result.select !== undefined) setSelectedId(result.select)
      if (result.clearName) setName('')
    } catch (cause) {
      if (alive.current) setFailure(cause instanceof Error ? cause.message : String(cause))
    } finally {
      inFlight.current = false
      if (alive.current) setBusy(false)
    }
  }

  function chart() {
    const current = target()
    if (!current) throw new Error('Select a loaded chart first')
    return current
  }

  async function importFile(file: File) {
    if (file.size > 5 * 1024 * 1024) throw new Error('Template file size must be at most 5 MB')
    const document = parseIndicatorTemplate(await file.text())
    const saved = await run((repository) => repository.importDocument(document))
    return { message: 'Template imported', select: saved.id }
  }

  // Each part of the form sits on its own full-width hairline.
  const section = cn('grid gap-2 border-t px-5 py-4', RULE)
  const label = 'text-sm leading-5 font-medium text-foreground'
  const field = 'max-md:h-11'

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Tip
        tip={{
          title: 'Indicator templates',
          sub: 'Save the studies on the selected chart, or apply a saved set',
        }}
      >
        <DialogTrigger asChild>
          <button type="button" data-workspace-control className={TB_BTN} aria-label="Templates">
            <ChromeIcon id="template" />
            <span className={TB_LABEL_WIDE}>Templates</span>
          </button>
        </DialogTrigger>
      </Tip>
      <DialogContent
        data-workspace-control
        className="max-h-[90dvh] gap-0 overflow-y-auto p-0 sm:max-w-xl"
        style={{ maxWidth: 'min(36rem, calc(100vw - 2rem))' }}
        // The close button is drawn below with the engine's close glyph, in
        // the primitive's place and size, and last in the dialog, where the
        // primitive puts its own.
        showCloseButton={false}
      >
        <DialogHeader className="py-4 pr-9 pl-5">
          <DialogTitle className="leading-6">Indicator templates</DialogTitle>
          <DialogDescription className="leading-5">
            Save studies and their styles, then apply them to the selected chart. Templates are
            saved for your account in this browser.
          </DialogDescription>
        </DialogHeader>
        {(failure || error || message || loading) && (
          <div className="grid gap-1 px-5 pb-4">
            {(failure || error) && (
              <p role="alert" className="text-sm leading-5 text-loss">
                {failure || error}
              </p>
            )}
            {message && <output className="text-sm leading-5 text-text-2">{message}</output>}
            {loading && <p className="text-sm leading-5 text-text-2">Loading templates…</p>}
          </div>
        )}
        <form
          className={section}
          onSubmit={(event) => {
            event.preventDefault()
            void perform(async () => {
              const indicators = chart().captureIndicatorTemplate()
              const saved = await run((repository) =>
                repository.createTemplate(name.trim(), indicators)
              )
              return { message: 'Template saved', select: saved.id, clearName: true }
            })
          }}
        >
          <label htmlFor={`${id}-new`} className={label}>
            New template name
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id={`${id}-new`}
              maxLength={120}
              value={name}
              onChange={(event) => setName(event.target.value)}
              className={cn('sm:flex-1', field)}
            />
            <Button type="submit" disabled={disabled || !name.trim()} className={TOUCH_BUTTON}>
              Save current studies
            </Button>
          </div>
        </form>
        <div className={section}>
          <label htmlFor={`${id}-saved`} className={label}>
            Saved template
          </label>
          <div className="relative min-w-0">
            <select
              id={`${id}-saved`}
              value={selected?.id ?? ''}
              disabled={disabled}
              className="h-8 w-full min-w-0 cursor-pointer appearance-none truncate rounded-md border border-edge bg-raised pr-7 pl-[9px] text-base text-foreground outline-none transition-colors duration-120 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 max-md:h-11 md:text-sm"
              onChange={(event) => setSelectedId(event.target.value)}
            >
              <option value="">Choose a template</option>
              {catalog?.templates.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
            <SelectCaret />
          </div>
          {catalog?.templates.length === 0 && (
            <p className="text-sm leading-5 text-text-2">No saved templates</p>
          )}
          {selected && (
            <>
              <p className="text-sm leading-5 text-text-2">
                {/* The count in mono, as every figure is; the words stay as written. */}
                {selected.indicators.length ? (
                  <>
                    <span className="font-mono">{selected.indicators.length}</span> studies
                  </>
                ) : (
                  'No studies'
                )}
              </p>
              <div className="flex flex-wrap gap-2">
                {(['replace', 'append'] as const).map((mode) => (
                  <Button
                    key={mode}
                    disabled={disabled}
                    variant={mode === 'replace' ? 'default' : 'outline'}
                    className={TOUCH_BUTTON}
                    onClick={() =>
                      void perform(async () => {
                        await chart().applyIndicatorTemplate(selected.indicators, mode)
                        return {
                          message:
                            mode === 'replace'
                              ? 'Studies replaced on the selected chart'
                              : 'Studies added to the selected chart',
                        }
                      })
                    }
                  >
                    {mode === 'replace' ? 'Replace studies' : 'Add studies'}
                  </Button>
                ))}
                <Button
                  variant="outline"
                  disabled={disabled}
                  className={TOUCH_BUTTON}
                  onClick={() =>
                    void perform(async () => {
                      const indicators = chart().captureIndicatorTemplate()
                      await run((repository) => repository.saveTemplate(selected.id, indicators))
                      return {
                        message: `${selected.name} now holds the ${indicators.length} ${
                          indicators.length === 1 ? 'study' : 'studies'
                        } on the selected chart`,
                      }
                    })
                  }
                >
                  Update with current chart
                </Button>
              </div>
              <label htmlFor={`${id}-rename`} className={cn(label, 'mt-2')}>
                Saved template name
              </label>
              <Input
                id={`${id}-rename`}
                maxLength={120}
                value={savedName}
                onChange={(event) => setSavedName(event.target.value)}
                className={field}
              />
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  disabled={disabled || !savedName.trim()}
                  className={TOUCH_BUTTON}
                  onClick={() =>
                    void perform(async () => {
                      await run((repository) =>
                        repository.rename('indicator-template', selected.id, savedName.trim())
                      )
                      return { message: 'Template renamed' }
                    })
                  }
                >
                  Rename
                </Button>
                <Button
                  variant="outline"
                  disabled={disabled}
                  className={TOUCH_BUTTON}
                  onClick={() =>
                    void perform(async () => {
                      const saved = await run((repository) =>
                        repository.duplicate(
                          'indicator-template',
                          selected.id,
                          `${selected.name.slice(0, 115)} copy`
                        )
                      )
                      return { message: 'Template duplicated', select: saved.id }
                    })
                  }
                >
                  Duplicate
                </Button>
                {/* Destructive, so outlined in the loss colour; the solid one is
                    kept for the confirming press below. */}
                <Button
                  variant="danger-outline"
                  disabled={disabled || confirmDelete}
                  className={TOUCH_BUTTON}
                  onClick={() => setConfirmDeleteId(selected.id)}
                >
                  Delete
                </Button>
                <Button
                  variant="outline"
                  disabled={disabled}
                  className={TOUCH_BUTTON}
                  onClick={() =>
                    void perform(async () => {
                      const json = await run((repository) =>
                        repository.exportDocument('indicator-template', selected.id)
                      )
                      if (!alive.current) return { message: '' }
                      const url = URL.createObjectURL(
                        new Blob([json], { type: 'application/json' })
                      )
                      try {
                        const anchor = document.createElement('a')
                        anchor.href = url
                        anchor.download = `${selected.name.replace(/[^\p{L}\p{N}_-]+/gu, '-').slice(0, 80) || 'indicator-template'}.json`
                        anchor.click()
                      } finally {
                        setTimeout(() => URL.revokeObjectURL(url), 0)
                      }
                      return { message: 'Template exported' }
                    })
                  }
                >
                  Export JSON
                </Button>
              </div>
              {confirmDelete && (
                <div
                  role="alertdialog"
                  aria-label="Delete template"
                  className="grid gap-2 rounded-md border border-loss/40 bg-loss-soft p-3"
                >
                  <p className="text-sm leading-5 text-foreground">
                    Delete the template {selected.name}? Charts that already use its studies keep
                    them. This cannot be undone.
                  </p>
                  <div className="flex flex-wrap justify-end gap-2">
                    <Button
                      variant="outline"
                      className={TOUCH_BUTTON}
                      onClick={() => setConfirmDeleteId(null)}
                    >
                      Keep template
                    </Button>
                    <Button
                      variant="destructive"
                      disabled={disabled}
                      className={TOUCH_BUTTON}
                      onClick={() =>
                        void perform(async () => {
                          await run((repository) =>
                            repository.remove('indicator-template', selected.id)
                          )
                          setConfirmDeleteId(null)
                          return { message: 'Template deleted', select: '' }
                        })
                      }
                    >
                      Delete template
                    </Button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
        <div className={cn(section, 'pb-5')}>
          <label htmlFor={`${id}-import`} className={label}>
            Import template JSON
          </label>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <Input
              id={`${id}-import`}
              type="file"
              accept="application/json,.json"
              disabled={disabled}
              className={cn(
                'cursor-pointer py-0 pl-[3px] text-text-3 file:mr-2 file:h-[24px] file:cursor-pointer file:rounded-sm file:border file:border-solid file:border-line file:bg-overlay file:px-[7px] file:text-xs file:text-foreground max-md:h-11 max-md:file:h-9 sm:flex-1',
                'file:my-[3px]'
              )}
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) void perform(() => importFile(file))
              }}
            />
            <Button
              variant="ghost"
              disabled={disabled}
              className={cn('self-start sm:self-auto', TOUCH_BUTTON)}
              onClick={() =>
                void perform(async () => {
                  await reload()
                  return { message: 'Templates refreshed' }
                })
              }
            >
              Refresh templates
            </Button>
          </div>
        </div>
        <DialogClose asChild>
          <button
            type="button"
            className="text-text-2 hover:bg-raised hover:text-foreground active:bg-pressed absolute top-2.5 right-2.5 inline-flex size-11 items-center justify-center rounded-md transition-colors duration-120 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none motion-reduce:transition-none md:top-3.5 md:right-3.5 md:size-9 xl:top-4 xl:right-4 xl:size-8 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-5 md:[&_svg:not([class*='size-'])]:size-4"
          >
            <ChromeIcon id="close" />
            <span className="sr-only">Close</span>
          </button>
        </DialogClose>
      </DialogContent>
    </Dialog>
  )
}

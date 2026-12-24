/**
 * A view's program drawn with one library, and the Sources line under it.
 *
 * `OpenUiViz.tsx` gives it the Intelligent UI library; `dashboardView.tsx`, a
 * chunk only a Dashboard view fetches, gives it the dashboard library.
 */

import {
  type Library,
  type LibraryActionEvent,
  type OpenUIError,
  Renderer,
  useDataSources,
} from '@openuidev/react-lang'
import { useCallback, useMemo, useRef, useSyncExternalStore } from 'react'
import { componentParameters } from '@/lib/agent/componentParameters'
import { prefillComposer } from '@/lib/agent/composer'
import { composerTextFor, type ViewActionEvent } from '@/lib/agent/viewActions'
import { SourceBook, type viewToolProvider } from '@/lib/agent/viewData'
import { useViewScope } from '@/lib/agent/viewScope'
import { OPEN_WEB_PAGE, openWebPage } from '@/lib/agent/webSources'
import type { ViewProgram } from '@/lib/agent/writtenFigures'
import { type agentViewLibrary, ViewSources } from './viewComponents'

type Required = Map<string, Set<string>>

function requiredOf(library: Library): Required {
  return new Map(
    Object.entries(componentParameters(library)).map(([name, parameters]) => [
      name,
      new Set(
        parameters.filter((parameter) => parameter.required).map((parameter) => parameter.name)
      ),
    ])
  )
}

export interface ViewLibrary {
  library: Library
  required: Required
  read: (markup: string) => ViewProgram
}

export function viewLibrary(library: Library, read: (markup: string) => ViewProgram): ViewLibrary {
  return { library, required: requiredOf(library), read }
}

/**
 * Whether a value of the wrong type dropped its component: lang-core prunes an
 * optional argument or a list item and draws the rest, but not a required one.
 */
function dropsItsPart(error: OpenUIError, required: Required): boolean {
  const name = error.path?.slice(1)
  if (!error.component || !name || name.includes('/')) return false
  return required.get(error.component)?.has(name) ?? false
}

/**
 * Whether the renderer left part of the view undrawn: a parse, validation or
 * render error. A read that failed is said beside its source, and a warning,
 * an argument past the last one or one the renderer drops still draws.
 */
function leftUndrawn(errors: readonly OpenUIError[], required: Required): boolean {
  return errors.some((error) => {
    if (error.severity === 'warning' || error.code === 'excess-args') return false
    if (error.source !== 'parser' && error.source !== 'runtime') return false
    return error.code !== 'type-mismatch' || dropsItsPart(error, required)
  })
}

function onViewAction(event: ViewActionEvent, sources: SourceBook) {
  if (event.type === OPEN_WEB_PAGE) {
    const page = sources.citedPage(event.params?.url)
    if (page) openWebPage(page)
    else console.warn('[agent viz] a page the view does not cite was refused')
    return
  }
  const text = composerTextFor(event)
  if (text === null) {
    console.warn('[agent viz] a view action was refused:', event.type)
    return
  }
  prefillComposer(text)
}

/**
 * Whether the view is reading something it has not read before: its first
 * read, or the new one a picker asked for. A live field's tick or a refresh of
 * the same read is not, so a live view does not flicker every second.
 */
function useFirstRead(): boolean {
  const { sources } = useViewScope()
  const data = useDataSources()
  useSyncExternalStore(sources.subscribe, sources.snapshot, sources.snapshot)
  if (!data) return false
  return Object.values(data.queries).some(
    (query) =>
      query.loading &&
      query.toolName !== undefined &&
      sources.get(SourceBook.key(query.toolName, query.args)) === undefined
  )
}

/** The view, dimmed under the library's spinner while it reads something new. */
function ViewContent() {
  const reading = useFirstRead()
  return (
    <div style={{ position: 'relative' }}>
      {reading ? <Renderer.QueryLoading /> : null}
      <Renderer.Content style={{ opacity: reading ? 0.7 : 1 }} />
    </div>
  )
}

export interface ViewStageProps {
  markup: string
  streaming: boolean
  provider: ReturnType<typeof viewToolProvider>
  state?: Record<string, unknown>
  onStateUpdate: (state: Record<string, unknown>) => void
}

export function ViewStage({
  drawnWith,
  markup,
  streaming,
  provider,
  state,
  onStateUpdate,
}: ViewStageProps & { drawnWith: ViewLibrary }) {
  const { sources } = useViewScope()
  const program = useMemo(() => drawnWith.read(markup), [drawnWith, markup])
  const failedToRender = useRef({ markup, failed: false })
  const onError = useCallback(
    (errors: OpenUIError[]) => {
      if (failedToRender.current.markup !== markup)
        failedToRender.current = { markup, failed: false }
      if (errors.some((error) => error.code === 'render-error'))
        failedToRender.current.failed = true
      sources.setUndrawn(failedToRender.current.failed || leftUndrawn(errors, drawnWith.required))
    },
    [markup, sources, drawnWith]
  )
  const onAction = useCallback(
    (event: LibraryActionEvent<typeof agentViewLibrary>) => onViewAction(event, sources),
    [sources]
  )
  return (
    <Renderer
      response={markup}
      library={drawnWith.library}
      isStreaming={streaming}
      toolProvider={provider}
      onAction={onAction}
      onStateUpdate={onStateUpdate}
      initialState={state}
      onError={onError}
    >
      <ViewContent />
      <ViewSources program={program} />
    </Renderer>
  )
}

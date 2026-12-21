/**
 * One view: a program `render_ui` drew, rendered with the view library.
 *
 * - **Reads go through one provider per view.** `Query` statements call
 *   `viewToolProvider`, which posts to OpenAlgo's view-data route or reads the
 *   browser's market data cache; live subscriptions are released on unmount.
 * - **Actions only fill the composer** (`lib/agent/viewActions.ts`), but
 *   one: a click on a page the view cites opens it (`lib/agent/webSources.ts`).
 * - **Picked values are kept** with the message that drew the view, so a
 *   reload shows the same timeframe, and are handed back as `initialState`.
 * - **A view with an id arrives whole**, so it reads while the rest of the
 *   answer streams. Only the single view an older server streamed in pieces
 *   is drawn with `isStreaming`, which holds the unresolved tail back.
 * - **Drawn by the Intelligent UI library**, Chart included (`AgentChart.tsx`).
 *   Its `ThemeProvider` scopes its variables to the view, follows OpenAlgo's
 *   light or dark mode (the analyzer's is dark) and sits on OpenAlgo's card
 *   and text colours (`VIEW_SURFACE`); charts keep the library's palette.
 * - **No URL is fetched** (`lib/agent/viewGuard.ts`).
 * - **A part the renderer could not draw is said** on the Sources line
 *   rather than left as a gap, until the program changes; `render_ui` refuses
 *   most such programs first.
 */

import { ThemeProvider } from '@openuidev/intelligent-ui-library'
import {
  type LibraryActionEvent,
  type OpenUIError,
  Renderer,
  useDataSources,
} from '@openuidev/react-lang'
import {
  Component,
  memo,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { prefillComposer } from '@/lib/agent/composer'
import { componentParameters } from '@/lib/agent/openuiLibrary'
import { composerTextFor, type ViewActionEvent } from '@/lib/agent/viewActions'
import {
  keptState,
  LiveFields,
  MAX_KEPT_PICKS,
  SourceBook,
  saveViewState,
  ViewVisibility,
  viewToolProvider,
} from '@/lib/agent/viewData'
import { guardView } from '@/lib/agent/viewGuard'
import { useViewHost, useViewScope, ViewScopeContext } from '@/lib/agent/viewScope'
import { VIEW_SURFACE } from '@/lib/agent/viewTokens'
import { OPEN_WEB_PAGE, openWebPage } from '@/lib/agent/webSources'
import { cn } from '@/lib/utils'
import { agentViewLibrary, ViewSources } from './viewComponents'

/** How long a picker must rest before its value is kept. */
const SAVE_DELAY_MS = 800

interface BoundaryProps {
  /** Clearing the caught error whenever this changes is what allows recovery. */
  resetKey: string
  children: ReactNode
}

interface BoundaryState {
  failed: boolean
  seen: string
}

const VIEW_FAILED = 'This view could not be drawn. Ask again to redraw it.'

/** Keep a render failure inside the view that caused it; a longer program retries. */
export class OpenUiBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { failed: false, seen: '' }

  static getDerivedStateFromError(): Partial<BoundaryState> {
    return { failed: true }
  }

  static getDerivedStateFromProps(
    props: BoundaryProps,
    state: BoundaryState
  ): Partial<BoundaryState> | null {
    if (props.resetKey === state.seen) return null
    return { failed: false, seen: props.resetKey }
  }

  componentDidCatch(error: unknown) {
    console.error('[agent viz] openui', error)
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <output className="block text-xs text-muted-foreground">{VIEW_FAILED}</output>
    )
  }
}

/**
 * Keep the values the trader picks, with the message that drew the view.
 *
 * A pick made while the answer is still being written, or before the chat is
 * saved, waits and is kept once it is; one still waiting when the view goes is
 * sent then. A refusal is said under the view rather than dropped.
 */
function useKeptState(conversationId: number | null, view: string, writing: boolean) {
  const pending = useRef<Record<string, unknown> | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [problem, setProblem] = useState('')

  const flush = useCallback(() => {
    const state = pending.current
    if (!state || writing || !view || conversationId === null) return
    void saveViewState(conversationId, view, state).then((outcome) => {
      if (pending.current !== state) return
      if (outcome.kept) {
        pending.current = null
        setProblem('')
      } else if (!outcome.retry) {
        pending.current = null
        setProblem(outcome.message ?? 'These picks could not be kept.')
      }
    })
  }, [conversationId, view, writing])

  const flushRef = useRef(flush)
  useEffect(() => {
    flushRef.current = flush
    flush()
  }, [flush])

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
      flushRef.current()
    },
    []
  )

  const keep = useCallback(
    (state: Record<string, unknown>) => {
      const kept = keptState(state)
      if (Object.keys(kept).length === 0) return
      if (Object.keys(kept).length > MAX_KEPT_PICKS) {
        setProblem(`A view keeps at most ${MAX_KEPT_PICKS} picked values; these were not kept.`)
        return
      }
      pending.current = kept
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(() => flushRef.current(), SAVE_DELAY_MS)
    },
    []
  )
  return { keep, problem }
}

function useOnScreen(frame: RefObject<HTMLDivElement | null>, visibility: ViewVisibility) {
  useEffect(() => {
    const node = frame.current
    if (!node || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      (entries) => {
        const last = entries[entries.length - 1]
        if (last) visibility.set(last.isIntersecting)
      },
      { rootMargin: '300px 0px' }
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [frame, visibility])
  useEffect(() => () => visibility.close(), [visibility])
}

const REQUIRED = new Map(
  Object.entries(componentParameters(agentViewLibrary)).map(([name, parameters]) => [
    name,
    new Set(parameters.filter((parameter) => parameter.required).map((parameter) => parameter.name)),
  ])
)

/**
 * Whether a value of the wrong type dropped its component: lang-core prunes an
 * optional argument or a list item and draws the rest, but not a required one.
 */
function dropsItsPart(error: OpenUIError): boolean {
  const name = error.path?.slice(1)
  if (!error.component || !name || name.includes('/')) return false
  return REQUIRED.get(error.component)?.has(name) ?? false
}

/**
 * Whether the renderer left part of the view undrawn: a parse, validation or
 * render error. A read that failed is said beside its source, and a warning,
 * an argument past the last one or one the renderer drops still draws.
 */
function leftUndrawn(errors: readonly OpenUIError[]): boolean {
  return errors.some((error) => {
    if (error.severity === 'warning' || error.code === 'excess-args') return false
    if (error.source !== 'parser' && error.source !== 'runtime') return false
    return error.code !== 'type-mismatch' || dropsItsPart(error)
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

export interface OpenUiVizProps {
  /** The whole program for this view so far. Incomplete while streaming. */
  markup: string
  /** True while the program itself is still arriving in pieces. */
  streaming?: boolean
  /** True while the answer holding the view is still being written, so not yet saved. */
  writing?: boolean
  /** The view's id, from its `ui` frame; empty for a view stored before ids. */
  view?: string
  /** The values picked in this view, as stored with the message. */
  state?: Record<string, unknown>
  /** The cited page addresses the server accepted for this view's `WebSources`. */
  pages?: readonly string[]
  className?: string
}

export const OpenUiViz = memo(function OpenUiViz({
  markup,
  streaming = false,
  writing = false,
  view = '',
  state,
  pages,
  className,
}: OpenUiVizProps) {
  const mode = useIsDarkTheme() ? 'dark' : 'light'
  const { conversationId } = useViewHost()
  const [live] = useState(() => new LiveFields(conversationId))
  const [sources] = useState(() => new SourceBook())
  const [visibility] = useState(() => new ViewVisibility())
  const provider = useMemo(
    () => viewToolProvider(conversationId, live, sources, visibility),
    [conversationId, live, sources, visibility]
  )
  const scope = useMemo(
    () => ({ conversationId, sources, visibility }),
    [conversationId, sources, visibility]
  )
  const { keep, problem } = useKeptState(conversationId, view, writing)
  const failedToRender = useRef({ markup, failed: false })
  const onError = useCallback(
    (errors: OpenUIError[]) => {
      if (failedToRender.current.markup !== markup) failedToRender.current = { markup, failed: false }
      if (errors.some((error) => error.code === 'render-error')) failedToRender.current.failed = true
      sources.setUndrawn(failedToRender.current.failed || leftUndrawn(errors))
    },
    [markup, sources]
  )
  const onAction = useCallback(
    (event: LibraryActionEvent<typeof agentViewLibrary>) => onViewAction(event, sources),
    [sources]
  )

  const frame = useRef<HTMLDivElement>(null)
  useOnScreen(frame, visibility)

  useEffect(() => () => live.release(), [live])
  const cited = (pages ?? []).join('\n')
  useLayoutEffect(() => sources.allow(cited ? cited.split('\n') : []), [cited, sources])
  const drawn = markup.trim().length > 0
  useLayoutEffect(() => (drawn && frame.current ? guardView(frame.current) : undefined), [drawn])

  if (!drawn) return null

  return (
    <ThemeProvider mode={mode} lightTheme={VIEW_SURFACE} darkTheme={VIEW_SURFACE}>
      <div
        ref={frame}
        className={cn('my-3 min-w-0', className)}
        data-view={view || undefined}
        data-view-mode={mode}
      >
        <OpenUiBoundary resetKey={markup}>
          <ViewScopeContext.Provider value={scope}>
            <Renderer
              response={markup}
              library={agentViewLibrary}
              isStreaming={streaming}
              toolProvider={provider}
              onAction={onAction}
              onStateUpdate={keep}
              initialState={state}
              onError={onError}
            >
              <ViewContent />
              <ViewSources />
            </Renderer>
          </ViewScopeContext.Provider>
        </OpenUiBoundary>
        {problem ? (
          <output className="mt-1 block text-xs text-muted-foreground">{problem}</output>
        ) : null}
      </div>
    </ThemeProvider>
  )
})

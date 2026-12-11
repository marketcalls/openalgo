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
 * - **Partial markup is the normal case.** While the turn streams, the program
 *   is incomplete and `isStreaming` holds the unresolved tail back.
 * - **Drawn by the Intelligent UI library, unchanged.** Its `ThemeProvider`
 *   scopes its variables to the view and follows OpenAlgo's light or dark
 *   mode; the analyzer's theme is a dark one.
 * - **No URL is fetched** (`lib/agent/viewGuard.ts`).
 */

import { ThemeProvider } from '@openuidev/intelligent-ui-library'
import { type LibraryActionEvent, Renderer } from '@openuidev/react-lang'
import {
  Component,
  memo,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { prefillComposer } from '@/lib/agent/composer'
import { composerTextFor, type ViewActionEvent } from '@/lib/agent/viewActions'
import {
  keptState,
  LiveFields,
  SourceBook,
  saveViewState,
  viewToolProvider,
} from '@/lib/agent/viewData'
import { guardView } from '@/lib/agent/viewGuard'
import { useViewHost, ViewScopeContext } from '@/lib/agent/viewScope'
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

/** Keep a render failure inside the view that caused it; a longer program retries. */
class OpenUiBoundary extends Component<BoundaryProps, BoundaryState> {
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
    return this.state.failed ? null : this.props.children
  }
}

function useKeptState(conversationId: number | null, view: string) {
  const pending = useRef<Record<string, unknown> | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const flush = useCallback(() => {
    const state = pending.current
    if (!state || conversationId === null || !view) return
    void saveViewState(conversationId, view, state).then((kept) => {
      if (kept && pending.current === state) pending.current = null
    })
  }, [conversationId, view])

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    []
  )

  return useCallback(
    (state: Record<string, unknown>) => {
      const kept = keptState(state)
      if (Object.keys(kept).length === 0) return
      pending.current = kept
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(flush, SAVE_DELAY_MS)
    },
    [flush]
  )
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

export interface OpenUiVizProps {
  /** The whole program for this view so far. Incomplete while streaming. */
  markup: string
  /** True while the turn is still writing. */
  streaming?: boolean
  /** The view's id, from its `ui` frame; empty for a view stored before ids. */
  view?: string
  /** The values picked in this view, as stored with the message. */
  state?: Record<string, unknown>
  className?: string
}

export const OpenUiViz = memo(function OpenUiViz({
  markup,
  streaming = false,
  view = '',
  state,
  className,
}: OpenUiVizProps) {
  const mode = useIsDarkTheme() ? 'dark' : 'light'
  const { conversationId } = useViewHost()
  const [live] = useState(() => new LiveFields())
  const [sources] = useState(() => new SourceBook())
  const provider = useMemo(
    () => viewToolProvider(conversationId, live, sources),
    [conversationId, live, sources]
  )
  const scope = useMemo(() => ({ conversationId, sources }), [conversationId, sources])
  const keep = useKeptState(conversationId, view)
  const onAction = useCallback(
    (event: LibraryActionEvent<typeof agentViewLibrary>) => onViewAction(event, sources),
    [sources]
  )

  const frame = useRef<HTMLDivElement>(null)

  useEffect(() => () => live.release(), [live])
  const drawn = markup.trim().length > 0
  useLayoutEffect(() => (drawn && frame.current ? guardView(frame.current) : undefined), [drawn])

  if (!drawn) return null

  return (
    <ThemeProvider mode={mode}>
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
              onError={() => undefined}
            >
              <Renderer.Content style={{ opacity: 1 }} />
              <ViewSources />
            </Renderer>
          </ViewScopeContext.Provider>
        </OpenUiBoundary>
      </div>
    </ThemeProvider>
  )
})

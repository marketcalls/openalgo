/**
 * One view: a program `render_ui` drew, rendered with the view library.
 *
 * - **Reads go through one provider per view.** `Query` statements call
 *   `viewToolProvider`, which posts to OpenAlgo's view-data route or reads the
 *   browser's market data cache; live subscriptions are released on unmount.
 * - **Actions only fill the composer** (`lib/agent/viewActions.ts`).
 * - **Picked values are kept** with the message that drew the view, so a
 *   reload shows the same timeframe, and are handed back as `initialState`.
 * - **Partial markup is the normal case.** While the turn streams, the program
 *   is incomplete and `isStreaming` holds the unresolved tail back.
 * - **`--openui-*` stays inside this block.** `ThemeProvider` writes to `body`
 *   unless given a selector, so it is given this wrapper's class.
 */

import { type LibraryActionEvent, Renderer } from '@openuidev/react-lang'
import { ThemeProvider } from '@openuidev/react-ui'
import '@openuidev/react-ui/components.css'
import {
  Component,
  memo,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { prefillComposer } from '@/lib/agent/composer'
import { composerTextFor } from '@/lib/agent/viewActions'
import {
  keptState,
  LiveFields,
  SourceBook,
  saveViewState,
  viewToolProvider,
} from '@/lib/agent/viewData'
import { useViewHost, ViewScopeContext } from '@/lib/agent/viewScope'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { agentViewLibrary } from './viewComponents'

const OPENUI_SCOPE = 'openalgo-openui-scope'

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

function onViewAction(event: LibraryActionEvent<typeof agentViewLibrary>) {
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
  const mode = useThemeStore((store) => store.mode)
  const { conversationId } = useViewHost()
  const [live] = useState(() => new LiveFields())
  const [sources] = useState(() => new SourceBook())
  const provider = useMemo(
    () => viewToolProvider(conversationId, live, sources),
    [conversationId, live, sources]
  )
  const scope = useMemo(() => ({ conversationId, sources }), [conversationId, sources])
  const keep = useKeptState(conversationId, view)

  useEffect(() => () => live.release(), [live])

  if (!markup.trim()) return null

  return (
    <ThemeProvider mode={mode} cssSelector={`.${OPENUI_SCOPE}`}>
      <div className={cn(OPENUI_SCOPE, 'my-3 min-w-0', className)} data-view={view || undefined}>
        <OpenUiBoundary resetKey={markup}>
          <ViewScopeContext.Provider value={scope}>
            <Renderer
              response={markup}
              library={agentViewLibrary}
              isStreaming={streaming}
              toolProvider={provider}
              onAction={onViewAction}
              onStateUpdate={keep}
              initialState={state}
              onError={() => undefined}
            >
              <Renderer.Content style={{ opacity: 1 }} />
            </Renderer>
          </ViewScopeContext.Provider>
        </OpenUiBoundary>
      </div>
    </ThemeProvider>
  )
})

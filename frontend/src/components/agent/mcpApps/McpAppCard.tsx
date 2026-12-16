// Partly ported from OpenMausBot (src/components/app/AppFrame.tsx, src/components/app/AppMessage.tsx, src/components/app/AppChrome.tsx), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: a connector view's card in OpenAlgo's chat, with a full screen view, Ask first calls and links that ask the trader.

import { useQuery } from '@tanstack/react-query'
import { Blocks, CircleAlert, Maximize2, Minimize2, RotateCw } from 'lucide-react'
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { AgentMcpApp } from '@/api/agent'
import {
  callViewRpc,
  getViewCall,
  getViewPage,
  type ViewCall,
  type ViewPage,
  ViewPageError,
} from '@/api/agentApps'
import { getMcpConnectors, mcpQueryKeys } from '@/api/agentMcp'
import { ConnectorLogo } from '@/components/agent/config/ConnectorLogo'
import { Button } from '@/components/ui/button'
import { appToolDefinition } from '@/lib/agent/mcpApps/app'
import {
  APP_FRAME_LIMITS,
  type AppCall,
  type AppDisplayMode,
  RPC_HOST_REFUSED,
} from '@/lib/agent/mcpApps/bridge'
import { appCsp, appNetwork, viewDocument } from '@/lib/agent/mcpApps/csp'
import { APP_FRAME_PATH, type AppFrameHost, mountAppFrame } from '@/lib/agent/mcpApps/frameHost'
import {
  appDimensions,
  appHostContext,
  appMaxHeight,
  appThemeContext,
} from '@/lib/agent/mcpApps/hostContext'
import { API_BASE_URL } from '@/lib/agent/stream'
import { useViewHost } from '@/lib/agent/viewScope'
import { cn } from '@/lib/utils'
import { AskToolDialog, OpenLinkDialog, type PendingAsk, type PendingLink } from './McpAppDialogs'
import { McpAppReport } from './McpAppReport'

const HOST_VERSION = '1'

const STILL_ASKING = 'The trader is still answering another call from this view.'
const STILL_LINKING = 'The trader is still answering another link from this view.'
const STILL_SENDING = 'Another message from a view is waiting for the running turn to end.'
const DECLINED = 'The trader did not allow this call.'

/** The height each view last reported, so a card reopened in this session keeps its size. */
const heights = new Map<string, number>()

function refused(message: string): { code: number; message: string } {
  return { code: RPC_HOST_REFUSED, message }
}

interface FrameProps {
  app: AgentMcpApp
  page: ViewPage
  data: ViewCall
  conversationId: number
  mode: AppDisplayMode
  height: number
  onHeight(height: number): void
  onMode(mode: AppDisplayMode): void
  onProblem(problem: string | null): void
  onLeft(): void
  ask(pending: Omit<PendingAsk, 'answer'>): Promise<boolean>
  confirmLink(url: string): Promise<boolean>
  send?: (text: string) => boolean
}

/** The view's frame. It mounts once per page; everything else reaches it through the host. */
function ViewFrame(props: FrameProps) {
  const box = useRef<HTMLDivElement | null>(null)
  const host = useRef<AppFrameHost | null>(null)
  const latest = useRef(props)
  useLayoutEffect(() => {
    latest.current = props
  })
  const { app, page, data, conversationId } = props

  useLayoutEffect(() => {
    const container = box.current
    if (!container) return
    const network = appNetwork(
      { connect: page.connect_domains, resources: page.resource_domains },
      { loopback: page.loopback, own: window.location.origin }
    )
    const call: AppCall = {
      tool: appToolDefinition(app),
      input: data.input,
      result: data.result,
      network,
    }
    const rpc = async (
      method: string,
      params: Record<string, unknown>,
      approval?: { id: string; approved: boolean }
    ): Promise<unknown> => {
      const outcome = await callViewRpc(conversationId, {
        page: app.page,
        method,
        params,
        ...(approval ? { approval } : {}),
      })
      if (outcome.ok) return outcome.result
      if (outcome.approval && !approval) {
        const { id } = outcome.approval
        const allowed = await latest.current.ask({
          tool: outcome.approval.tool,
          connector: outcome.approval.title || app.server_title,
          arguments: outcome.approval.arguments,
        })
        if (allowed) return rpc(method, params, { id, approved: true })
        void callViewRpc(conversationId, {
          page: app.page,
          method,
          params,
          approval: { id, approved: false },
        })
        throw refused(DECLINED)
      }
      if ((outcome.status === 403 && !outcome.approvalClosed) || outcome.status === 0) {
        latest.current.onProblem(outcome.message)
      }
      throw { code: outcome.code, message: outcome.message }
    }
    const mounted = mountAppFrame({
      container,
      call,
      document: viewDocument(page.html, appCsp(network)),
      frameUrl: `${API_BASE_URL}${APP_FRAME_PATH}`,
      title: `${app.server_title}: ${app.tool_title}`,
      height: latest.current.height,
      hostContext: appHostContext({
        mode: latest.current.mode,
        box: { width: container.clientWidth || 600, height: container.clientHeight },
      }),
      hostVersion: HOST_VERSION,
      onLeft: () => latest.current.onLeft(),
      adapter: {
        callRpc: (method, params) => rpc(method, params),
        async sendMessage(text) {
          const send = latest.current.send
          if (!send) throw refused('This chat cannot take a message from the view.')
          if (!send(`From ${app.server_title}: ${text}`)) throw refused(STILL_SENDING)
        },
        async openLink(url) {
          if (!(await latest.current.confirmLink(url))) {
            throw refused('The trader did not open the link.')
          }
          window.open(url, '_blank', 'noopener,noreferrer')
        },
        requestDisplayMode(mode) {
          latest.current.onMode(mode)
          return mode
        },
        resize: (height) => latest.current.onHeight(height),
        teardownRequested: () => latest.current.onLeft(),
      },
    })
    host.current = mounted

    const theme =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => mounted.contextChanged(appThemeContext()))
    theme?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-theme'],
    })
    let timer: ReturnType<typeof setTimeout> | undefined
    const measure = () => {
      timer = undefined
      const box = { width: container.clientWidth, height: container.clientHeight }
      if (box.width <= 0) return
      mounted.contextChanged({ containerDimensions: appDimensions(latest.current.mode, box) })
    }
    const later = () => {
      if (timer === undefined) timer = setTimeout(measure, 150)
    }
    const sized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(later)
    sized?.observe(container)
    return () => {
      theme?.disconnect()
      sized?.disconnect()
      if (timer !== undefined) clearTimeout(timer)
      host.current = null
      mounted.retire()
    }
  }, [app, page, data, conversationId])

  const { mode } = props
  useEffect(() => {
    const mounted = host.current
    const container = box.current
    if (!mounted || !container) return
    mounted.fill(mode === 'fullscreen')
    mounted.contextChanged({
      displayMode: mode,
      containerDimensions: appDimensions(mode, {
        width: container.clientWidth,
        height: container.clientHeight,
      }),
    })
  }, [mode])

  return (
    <div
      ref={box}
      data-mcp-app-box
      className={cn('w-full', mode === 'fullscreen' && 'min-h-0 flex-1')}
      style={mode === 'fullscreen' ? undefined : { height: props.height }}
    />
  )
}

/** The mark of a connector that sent no logo of its own. */
function ConnectorMark() {
  return (
    <span className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground">
      <Blocks className="h-4 w-4" aria-hidden />
    </span>
  )
}

type Problem = { kind: 'refused'; text: string } | { kind: 'left' } | null

/** Why the view is not showing, or what it was refused, with Open again where that can help. */
function ViewStrip({ text, onReopen }: { text: string | null; onReopen: (() => void) | null }) {
  if (!text) return null
  return (
    <output className="flex items-center gap-2 border-t border-border px-3 py-2 text-xs text-muted-foreground">
      <CircleAlert className="h-4 w-4 shrink-0 text-destructive" aria-hidden />
      <span className="min-w-0 flex-1 break-words">{text}</span>
      {onReopen && (
        <Button type="button" variant="ghost" size="sm" onClick={onReopen}>
          <RotateCw className="h-4 w-4" aria-hidden />
          Open again
        </Button>
      )}
    </output>
  )
}

/** Why the card shows no view, or the view's last refusal; null when all is well. */
function stripText(
  title: string,
  state: { off: boolean; left: boolean; problem: Problem; failure: string | null }
): string | null {
  if (state.off) return `Views from ${title} are switched off in Settings.`
  if (state.left) return `${title}'s view opened another page, so OpenAlgo closed it.`
  if (state.problem?.kind === 'refused') return state.problem.text
  return state.failure
}

function keptRetry(count: number, error: unknown): boolean {
  return !(error instanceof ViewPageError && error.missing) && count < 2
}

function sameApp(a: { app: AgentMcpApp }, b: { app: AgentMcpApp }): boolean {
  return a.app === b.app || JSON.stringify(a.app) === JSON.stringify(b.app)
}

/**
 * A connector tool's own view, in place of the call's step: the connector's
 * name and icon, a full screen button and a report button, then the view at
 * the card's width, as tall as it asks to be. A stored turn read again keeps
 * the running view.
 */
export const McpAppCard = memo(function McpAppCard({ app }: { app: AgentMcpApp }) {
  const { conversationId, sendMessage } = useViewHost()
  const key = `${conversationId}:${app.page}:${app.tool}`
  const [height, setHeight] = useState(
    () => heights.get(key) ?? Math.min(APP_FRAME_LIMITS.defaultHeight, appMaxHeight())
  )
  const [mode, setMode] = useState<AppDisplayMode>('inline')
  const [problem, setProblem] = useState<Problem>(null)
  const [generation, setGeneration] = useState(0)
  const [pendingAsk, setPendingAsk] = useState<PendingAsk | null>(null)
  const [pendingLink, setPendingLink] = useState<PendingLink | null>(null)

  const connectors = useQuery({ queryKey: mcpQueryKeys.list(), queryFn: getMcpConnectors })
  const connector = connectors.data?.servers.find((item) => item.key === app.server)
  const off = connector?.show_views === false
  const wanted = conversationId !== null && !connectors.isPending && !off
  const page = useQuery({
    queryKey: ['agent', 'mcp-app-page', conversationId, app.page],
    queryFn: ({ signal }) => getViewPage(conversationId as number, app.page, signal),
    enabled: wanted,
    staleTime: Number.POSITIVE_INFINITY,
    retry: keptRetry,
  })
  const data = useQuery({
    queryKey: ['agent', 'mcp-app-call', conversationId, app.call],
    queryFn: ({ signal }) => getViewCall(conversationId as number, app.call, signal),
    enabled: wanted,
    staleTime: Number.POSITIVE_INFINITY,
    retry: keptRetry,
  })

  const onHeight = useCallback(
    (next: number) => {
      heights.set(key, next)
      setHeight(next)
    },
    [key]
  )
  const onProblem = useCallback(
    (text: string | null) => setProblem(text ? { kind: 'refused', text } : null),
    []
  )
  const onLeft = useCallback(() => {
    setMode('inline')
    setProblem({ kind: 'left' })
  }, [])
  const asking = useRef(false)
  const linking = useRef(false)
  const ask = useCallback((pending: Omit<PendingAsk, 'answer'>) => {
    if (asking.current) return Promise.reject(refused(STILL_ASKING))
    asking.current = true
    return new Promise<boolean>((resolve) =>
      setPendingAsk({
        ...pending,
        answer: (allowed) => {
          asking.current = false
          resolve(allowed)
        },
      })
    )
  }, [])
  const confirmLink = useCallback((url: string) => {
    if (linking.current) return Promise.reject(refused(STILL_LINKING))
    linking.current = true
    return new Promise<boolean>((resolve) =>
      setPendingLink({
        url,
        answer: (open) => {
          linking.current = false
          resolve(open)
        },
      })
    )
  }, [])
  const reopen = () => {
    setProblem(null)
    setGeneration((count) => count + 1)
    if (page.isError) void page.refetch()
    if (data.isError) void data.refetch()
  }

  useEffect(() => {
    if (mode !== 'fullscreen') return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMode('inline')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [mode])

  if (conversationId === null) return null
  const expanded = mode === 'fullscreen' && !off
  const left = problem?.kind === 'left'
  const error = page.error ?? data.error
  const failure = error instanceof ViewPageError ? error.message : null
  const ready = page.data && data.data ? { page: page.data, data: data.data } : null
  const title = connector?.title ?? app.server_title

  return (
    <>
      {expanded && <div className="fixed inset-0 z-40 bg-black/50" aria-hidden />}
      <section
        aria-label={`${title}: ${app.tool_title}`}
        data-mcp-app={app.server}
        data-mcp-app-mode={mode}
        className={cn(
          'flex min-w-0 flex-col overflow-hidden border border-border bg-card',
          expanded ? 'fixed inset-2 z-50 rounded-xl shadow-lg md:inset-6' : 'w-full rounded-lg'
        )}
      >
        <header className="flex min-h-11 shrink-0 items-center gap-2 border-b border-border px-3 py-1.5">
          {connector ? (
            <ConnectorLogo connector={connector} fallback={<ConnectorMark />} />
          ) : (
            <ConnectorMark />
          )}
          <span className="min-w-0 flex-1 truncate text-sm font-medium" title={title}>
            {title}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className="text-muted-foreground hover:text-foreground"
            onClick={() => setMode(expanded ? 'inline' : 'fullscreen')}
            disabled={left || off || !ready}
            aria-label={expanded ? 'Exit full screen' : 'Full screen'}
            title={expanded ? 'Exit full screen' : 'Full screen'}
          >
            {expanded ? (
              <Minimize2 className="h-4 w-4" aria-hidden />
            ) : (
              <Maximize2 className="h-4 w-4" aria-hidden />
            )}
          </Button>
          <McpAppReport app={app} page={page.data ?? null} connector={connector ?? null} />
        </header>
        {ready && !left && !off ? (
          <ViewFrame
            key={generation}
            app={app}
            page={ready.page}
            data={ready.data}
            conversationId={conversationId}
            mode={mode}
            height={height}
            onHeight={onHeight}
            onMode={setMode}
            onProblem={onProblem}
            onLeft={onLeft}
            ask={ask}
            confirmLink={confirmLink}
            send={sendMessage}
          />
        ) : (page.isPending || data.isPending) && !off && !failure ? (
          <div className="w-full animate-pulse bg-muted" style={{ height }} aria-hidden />
        ) : null}
        <ViewStrip
          text={stripText(title, { off, left, problem, failure })}
          onReopen={
            !off && (left || (failure && !(error as ViewPageError).missing)) ? reopen : null
          }
        />
      </section>
      <AskToolDialog pending={pendingAsk} onDone={() => setPendingAsk(null)} />
      <OpenLinkDialog pending={pendingLink} onDone={() => setPendingLink(null)} />
    </>
  )
}, sameApp)

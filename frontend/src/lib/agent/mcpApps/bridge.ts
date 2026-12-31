// Partly ported from OpenMausBot (shared/app-frame/bridge.ts, packages/phone-protocol/src/app-rpc.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: connector views only, a full screen display mode, no model context updates.

/**
 * The host side of the MCP Apps bridge (io.modelcontextprotocol/ui, stable
 * 2026-01-26) for one connector view's frame.
 *
 * It never touches a window: the frame host hands it each `message` event and
 * an adapter for the rest, so every rule here is tested without a browser.
 *
 * Security invariants:
 * - Only the frame's own window is heard, and only well-formed JSON-RPC 2.0 of
 *   at most 1,000,000 bytes.
 * - Nothing but the answer to `ui/initialize` reaches a view before it says
 *   `ui/notifications/initialized`.
 * - A view's server calls go to the host, which sends them to the view's own
 *   connector and nowhere else; a link opens, a message is sent and the view
 *   goes full screen only after the trader clicked in the view, the first two
 *   under a rate limit.
 */

/** The MCP Apps protocol version this host speaks. */
export const APP_PROTOCOL_VERSION = '2026-01-26'

/** JSON-RPC: the method does not exist here. */
export const RPC_METHOD_NOT_FOUND = -32601
/** JSON-RPC: the params are not what the method takes. */
export const RPC_INVALID_PARAMS = -32602
/** The host refused: not allowed, not now, or the connector said no. */
export const RPC_HOST_REFUSED = -32000

/** The server calls a view may make, sent on to its own connector. */
export const APP_RPC_METHODS = [
  'tools/call',
  'tools/list',
  'resources/read',
  'resources/list',
] as const
export type AppRpcMethod = (typeof APP_RPC_METHODS)[number]

export const APP_FRAME_LIMITS = {
  messageBytes: 1_000_000,
  minHeight: 80,
  defaultHeight: 360,
  /** When the host context names no maxHeight. */
  maxHeight: 720,
  linkChars: 2_048,
  messageChars: 4_000,
  teardownMs: 1_000,
  logsPerMinute: 50,
  /** [window ms, max calls] pairs, all of which must have room. */
  rates: {
    message: [
      [3_000, 1],
      [600_000, 10],
    ] as ReadonlyArray<readonly [number, number]>,
    openLink: [[2_000, 1]] as ReadonlyArray<readonly [number, number]>,
    rpc: [
      [10_000, 10],
      [600_000, 120],
    ] as ReadonlyArray<readonly [number, number]>,
  },
} as const

export type JsonRpcId = string | number

export interface JsonRpcError {
  code: number
  message: string
}

export type JsonRpcMessage =
  | { jsonrpc: '2.0'; id: JsonRpcId; method: string; params?: Record<string, unknown> }
  | { jsonrpc: '2.0'; method: string; params?: Record<string, unknown> }
  | { jsonrpc: '2.0'; id: JsonRpcId; result: unknown }
  | { jsonrpc: '2.0'; id: JsonRpcId; error: JsonRpcError }

export type AppDisplayMode = 'inline' | 'fullscreen'

/** McpUiHostContext, as this host fills it. */
export interface AppHostContext {
  theme?: 'light' | 'dark'
  styles?: { variables?: Record<string, string | undefined> }
  displayMode?: AppDisplayMode
  availableDisplayModes?: AppDisplayMode[]
  containerDimensions?: { width?: number; maxWidth?: number; height?: number; maxHeight?: number }
  locale?: string
  timeZone?: string
  platform?: 'desktop' | 'web' | 'mobile'
  deviceCapabilities?: { touch?: boolean; hover?: boolean }
  userAgent?: string
  toolInfo?: { tool: Record<string, unknown> }
  [key: string]: unknown
}

/** The call a view was made for: its tool, the input it ran with and its answer. */
export interface AppCall {
  tool: Record<string, unknown>
  input: Record<string, unknown>
  result: Record<string, unknown>
  network: { connect: readonly string[]; resources: readonly string[] }
}

export interface AppBridgeAdapter {
  post(message: JsonRpcMessage): void
  /** Resolves with the JSON-RPC `result`; rejects with { code, message }. */
  callRpc(method: AppRpcMethod, params: Record<string, unknown>): Promise<unknown>
  sendMessage(text: string): Promise<void>
  /** Resolves once the trader agreed and the link opened; rejects when they did not. */
  openLink(url: string): Promise<void>
  /** Resolves with the mode now shown. */
  requestDisplayMode(mode: AppDisplayMode): AppDisplayMode
  resize(height: number): void
  engaged(): boolean
  teardownRequested(): void
  now(): number
}

export interface AppBridgeOptions {
  call: AppCall
  hostContext: AppHostContext
  adapter: AppBridgeAdapter
  /** The frame's window: a message event whose `source` is anything else is dropped. */
  source(): unknown
  /** hostInfo.version */
  hostVersion: string
  /** notifications/message from the view, at most 50 a minute. */
  log?(params: unknown): void
  timers?: { set(run: () => void, ms: number): unknown; clear(handle: unknown): void }
}

export interface AppBridge {
  handleMessage(event: { source: unknown; data: unknown }): void
  /** Sent as host-context-changed once the view is initialized, else folded into what it will be sent. */
  contextChanged(partial: AppHostContext): void
  /** ui/resource-teardown; resolves when the view answers or after 1 s. */
  teardown(): Promise<void>
  dispose(): void
  readonly initialized: boolean
}

export function hostCapabilities(call: AppCall): Record<string, unknown> {
  return {
    openLinks: {},
    logging: {},
    message: { text: {} },
    serverTools: {},
    serverResources: {},
    sandbox: {
      permissions: {},
      csp: {
        connectDomains: [...call.network.connect],
        resourceDomains: [...call.network.resources],
      },
    },
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function isId(value: unknown): value is JsonRpcId {
  return (
    (typeof value === 'string' && value.length <= 200) ||
    (typeof value === 'number' && Number.isFinite(value))
  )
}

function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length
}

function jsonBytes(value: unknown): number | null {
  let text: string | undefined
  try {
    text = JSON.stringify(value)
  } catch {
    return null
  }
  if (text === undefined) return null
  if (text.length * 3 <= APP_FRAME_LIMITS.messageBytes) return text.length
  return utf8Bytes(text)
}

export function asJsonRpcMessage(data: unknown): JsonRpcMessage | null {
  if (!isRecord(data) || data.jsonrpc !== '2.0') return null
  const bytes = jsonBytes(data)
  if (bytes === null || bytes > APP_FRAME_LIMITS.messageBytes) return null
  if (data.params !== undefined && !isRecord(data.params)) return null
  if (typeof data.method === 'string') {
    if (!data.method || data.method.length > 200) return null
    if ('id' in data && !isId(data.id)) return null
    return data as JsonRpcMessage
  }
  if (data.method !== undefined || !isId(data.id)) return null
  if ('result' in data) return data as JsonRpcMessage
  if (
    isRecord(data.error) &&
    typeof data.error.code === 'number' &&
    typeof data.error.message === 'string'
  ) {
    return data as JsonRpcMessage
  }
  return null
}

function rateLimiter(rules: ReadonlyArray<readonly [number, number]>, now: () => number) {
  const stamps: number[] = []
  const longest = Math.max(...rules.map(([ms]) => ms))
  return {
    take(): boolean {
      const at = now()
      while (stamps.length && at - stamps[0] >= longest) stamps.shift()
      for (const [ms, max] of rules) {
        if (stamps.filter((stamp) => at - stamp < ms).length >= max) return false
      }
      stamps.push(at)
      return true
    },
  }
}

function rpcErrorFrom(error: unknown): JsonRpcError {
  if (isRecord(error) && typeof error.code === 'number' && Number.isInteger(error.code)) {
    return {
      code: error.code,
      message:
        typeof error.message === 'string' && error.message
          ? error.message
          : 'OpenAlgo refused this.',
    }
  }
  return {
    code: RPC_HOST_REFUSED,
    message:
      error instanceof Error && error.message ? error.message : 'OpenAlgo could not do that.',
  }
}

/** An http or https link of at most 2,048 characters with no user name or password, or null. */
export function openableLink(value: unknown): string | null {
  if (typeof value !== 'string' || !value || value.length > APP_FRAME_LIMITS.linkChars) return null
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
  if (url.username || url.password) return null
  return url.href.length <= APP_FRAME_LIMITS.linkChars ? url.href : null
}

function messageText(params: Record<string, unknown> | undefined): string | null {
  if (
    !params ||
    params.role !== 'user' ||
    !Array.isArray(params.content) ||
    params.content.length === 0
  ) {
    return null
  }
  const texts: string[] = []
  for (const block of params.content) {
    if (!isRecord(block) || block.type !== 'text' || typeof block.text !== 'string') return null
    texts.push(block.text)
  }
  const text = texts.join('\n').trim()
  return text && text.length <= APP_FRAME_LIMITS.messageChars ? text : null
}

function rpcParamsProblem(method: AppRpcMethod, params: Record<string, unknown>): string | null {
  if (method === 'tools/call') {
    const named = typeof params.name === 'string' && params.name.length > 0
    return named && (params.arguments === undefined || isRecord(params.arguments))
      ? null
      : 'tools/call needs {name, arguments?}.'
  }
  if (method === 'resources/read' && typeof params.uri !== 'string') {
    return 'resources/read needs {uri}.'
  }
  return null
}

export function createAppBridge(options: AppBridgeOptions): AppBridge {
  const { call, adapter } = options
  const timers = options.timers ?? {
    set: (run: () => void, ms: number) => setTimeout(run, ms),
    clear: (handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>),
  }
  const now = () => adapter.now()
  let context: AppHostContext = { ...options.hostContext, toolInfo: { tool: call.tool } }
  let pendingContext: AppHostContext | null = null
  let answeredInitialize = false
  let initialized = false
  let disposed = false
  let toolNotificationsSent = false
  let hostSeq = 0
  const hostRequests = new Map<JsonRpcId, (message: JsonRpcMessage) => void>()
  const rates = {
    message: rateLimiter(APP_FRAME_LIMITS.rates.message, now),
    openLink: rateLimiter(APP_FRAME_LIMITS.rates.openLink, now),
    rpc: rateLimiter(APP_FRAME_LIMITS.rates.rpc, now),
    log: rateLimiter([[60_000, APP_FRAME_LIMITS.logsPerMinute]], now),
  }

  const post = (message: JsonRpcMessage) => {
    if (disposed) return
    try {
      adapter.post(message)
    } catch {
      // The frame went away mid-send.
    }
  }
  const respond = (id: JsonRpcId, result: unknown) => post({ jsonrpc: '2.0', id, result })
  const fail = (id: JsonRpcId, code: number, message: string) =>
    post({ jsonrpc: '2.0', id, error: { code, message } })

  const maxHeight = () => {
    const fromContext = context.containerDimensions?.maxHeight
    const max =
      typeof fromContext === 'number' && fromContext > 0 ? fromContext : APP_FRAME_LIMITS.maxHeight
    return Math.max(APP_FRAME_LIMITS.minHeight, max)
  }

  const afterInitialized = () => {
    if (!toolNotificationsSent) {
      toolNotificationsSent = true
      post({
        jsonrpc: '2.0',
        method: 'ui/notifications/tool-input',
        params: { arguments: call.input },
      })
      post({ jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: call.result })
    }
    if (pendingContext) {
      const partial = pendingContext
      pendingContext = null
      post({ jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: partial })
    }
  }

  const onRpc = async (id: JsonRpcId, method: AppRpcMethod, params: Record<string, unknown>) => {
    const problem = rpcParamsProblem(method, params)
    if (problem) return fail(id, RPC_INVALID_PARAMS, problem)
    if (!rates.rpc.take()) {
      return fail(id, RPC_HOST_REFUSED, 'Too many calls from this view. Wait a moment.')
    }
    try {
      respond(id, (await adapter.callRpc(method, params)) ?? {})
    } catch (error) {
      const failure = rpcErrorFrom(error)
      fail(id, failure.code, failure.message)
    }
  }

  const onOpenLink = async (id: JsonRpcId, params: Record<string, unknown> | undefined) => {
    if (!adapter.engaged()) {
      return fail(id, RPC_HOST_REFUSED, 'Links open only after the trader clicks in the view.')
    }
    const url = openableLink(params?.url)
    if (!url) {
      return fail(
        id,
        RPC_INVALID_PARAMS,
        'Only http and https links of at most 2,048 characters, without a user name or password, can be opened.'
      )
    }
    if (!rates.openLink.take()) {
      return fail(id, RPC_HOST_REFUSED, 'Too many links from this view. Wait a moment.')
    }
    try {
      await adapter.openLink(url)
      return respond(id, {})
    } catch (error) {
      return fail(id, RPC_HOST_REFUSED, rpcErrorFrom(error).message)
    }
  }

  const onMessage = async (id: JsonRpcId, params: Record<string, unknown> | undefined) => {
    if (!adapter.engaged()) {
      return fail(
        id,
        RPC_HOST_REFUSED,
        'Messages are sent only after the trader clicks in the view.'
      )
    }
    const text = messageText(params)
    if (text === null) {
      return fail(
        id,
        RPC_INVALID_PARAMS,
        `Only text messages of 1 to ${APP_FRAME_LIMITS.messageChars} characters can be sent.`
      )
    }
    if (!rates.message.take()) {
      return fail(id, RPC_HOST_REFUSED, 'Too many messages from this view. Wait a moment.')
    }
    try {
      await adapter.sendMessage(text)
      return respond(id, {})
    } catch (error) {
      return fail(id, RPC_HOST_REFUSED, rpcErrorFrom(error).message)
    }
  }

  const onRequest = async (
    id: JsonRpcId,
    method: string,
    params: Record<string, unknown> | undefined
  ) => {
    if (method === 'ui/initialize') {
      answeredInitialize = true
      return respond(id, {
        protocolVersion: APP_PROTOCOL_VERSION,
        hostInfo: { name: 'openalgo', version: options.hostVersion },
        hostCapabilities: hostCapabilities(call),
        hostContext: context,
      })
    }
    if (!initialized) return
    switch (method) {
      case 'ping':
        return respond(id, {})
      case 'ui/request-display-mode': {
        const wanted = params?.mode
        if (wanted !== 'inline' && wanted !== 'fullscreen') {
          return fail(id, RPC_INVALID_PARAMS, 'The display mode is inline or fullscreen.')
        }
        if (wanted === 'fullscreen' && !adapter.engaged()) {
          return respond(id, { mode: context.displayMode ?? 'inline' })
        }
        return respond(id, { mode: adapter.requestDisplayMode(wanted) })
      }
      case 'ui/open-link':
        return onOpenLink(id, params)
      case 'ui/message':
        return onMessage(id, params)
      default:
        if ((APP_RPC_METHODS as readonly string[]).includes(method)) {
          return onRpc(id, method as AppRpcMethod, params ?? {})
        }
        return fail(id, RPC_METHOD_NOT_FOUND, 'Method not found')
    }
  }

  const onNotification = (method: string, params: Record<string, unknown> | undefined) => {
    if (method === 'ui/notifications/initialized') {
      if (!answeredInitialize || initialized) return
      initialized = true
      afterInitialized()
      return
    }
    if (!initialized) return
    switch (method) {
      case 'ui/notifications/size-changed': {
        const height = params?.height
        if (typeof height !== 'number' || !Number.isFinite(height)) return
        adapter.resize(
          Math.round(Math.min(maxHeight(), Math.max(APP_FRAME_LIMITS.minHeight, height)))
        )
        return
      }
      case 'notifications/message':
        if (options.log && rates.log.take()) options.log(params)
        return
      case 'ui/notifications/request-teardown':
        adapter.teardownRequested()
        return
      default:
    }
  }

  return {
    get initialized() {
      return initialized
    },
    handleMessage(event) {
      if (disposed) return
      const frame = options.source()
      if (frame === null || frame === undefined || event.source !== frame) return
      const message = asJsonRpcMessage(event.data)
      if (!message) return
      if ('method' in message) {
        if ('id' in message) void onRequest(message.id, message.method, message.params)
        else onNotification(message.method, message.params)
        return
      }
      const waiting = hostRequests.get(message.id)
      if (waiting) {
        hostRequests.delete(message.id)
        waiting(message)
      }
    },
    contextChanged(partial) {
      if (disposed) return
      context = { ...context, ...partial }
      if (initialized) {
        post({ jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: partial })
      } else if (answeredInitialize) {
        pendingContext = { ...pendingContext, ...partial }
      }
    },
    teardown() {
      if (disposed || !initialized) return Promise.resolve()
      return new Promise<void>((resolve) => {
        const id = `host:${++hostSeq}`
        let done = false
        const finish = () => {
          if (done) return
          done = true
          hostRequests.delete(id)
          timers.clear(timer)
          resolve()
        }
        const timer = timers.set(finish, APP_FRAME_LIMITS.teardownMs)
        hostRequests.set(id, finish)
        post({ jsonrpc: '2.0', id, method: 'ui/resource-teardown', params: {} })
      })
    },
    dispose() {
      disposed = true
      for (const waiting of hostRequests.values()) waiting({ jsonrpc: '2.0', id: '', result: {} })
      hostRequests.clear()
    },
  }
}

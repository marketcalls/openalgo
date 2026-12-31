// Partly ported from OpenMausBot (shared/app-frame/bridge.test.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: the cases of a connector view on OpenAlgo's bridge.

import { describe, expect, it } from 'vitest'
import {
  APP_FRAME_LIMITS,
  type AppBridgeAdapter,
  type AppCall,
  type AppHostContext,
  createAppBridge,
  type JsonRpcMessage,
  openableLink,
  RPC_HOST_REFUSED,
  RPC_INVALID_PARAMS,
  RPC_METHOD_NOT_FOUND,
} from './bridge'

const FRAME = { name: 'frame window' }
const OTHER = { name: 'some other window' }

const CALL: AppCall = {
  tool: { name: 'create_view', title: 'Draw Diagram', inputSchema: { type: 'object' } },
  input: { elements: '[]' },
  result: {
    content: [{ type: 'text', text: 'Diagram displayed.' }],
    structuredContent: { id: 'c1' },
  },
  network: { connect: ['https://esm.sh'], resources: ['https://esm.sh'] },
}

function harness(
  context: AppHostContext = { theme: 'dark', containerDimensions: { width: 600, maxHeight: 500 } }
) {
  let clock = 1_000_000
  let engaged = true
  let linkAnswer = true
  const timers: Array<{ at: number; run: () => void; live: boolean }> = []
  const sent: JsonRpcMessage[] = []
  const calls = {
    rpc: [] as Array<{ method: string; params: unknown }>,
    messages: [] as string[],
    links: [] as string[],
    modes: [] as string[],
    heights: [] as number[],
    teardowns: 0,
    logs: [] as unknown[],
  }
  let rpcAnswer: (method: string, params: Record<string, unknown>) => Promise<unknown> =
    async () => ({ content: [] })
  const adapter: AppBridgeAdapter = {
    post: (message) => {
      sent.push(message)
    },
    callRpc: (method, params) => {
      calls.rpc.push({ method, params })
      return rpcAnswer(method, params)
    },
    sendMessage: async (text) => {
      calls.messages.push(text)
    },
    openLink: async (url) => {
      calls.links.push(url)
      if (!linkAnswer) throw new Error('The trader did not open the link.')
    },
    requestDisplayMode: (mode) => {
      calls.modes.push(mode)
      return mode
    },
    resize: (height) => {
      calls.heights.push(height)
    },
    engaged: () => engaged,
    teardownRequested: () => {
      calls.teardowns += 1
    },
    now: () => clock,
  }
  const bridge = createAppBridge({
    call: CALL,
    hostContext: context,
    adapter,
    source: () => FRAME,
    hostVersion: '1',
    log: (params) => calls.logs.push(params),
    timers: {
      set: (run, ms) => {
        const timer = { at: clock + ms, run, live: true }
        timers.push(timer)
        return timer
      },
      clear: (handle) => {
        ;(handle as { live: boolean }).live = false
      },
    },
  })
  let nextId = 1
  const send = (data: unknown, source: unknown = FRAME) => bridge.handleMessage({ source, data })
  const flush = () => new Promise((done) => setTimeout(done, 0))
  const request = async (method: string, params?: Record<string, unknown>) => {
    const id = nextId++
    const before = sent.length
    send({ jsonrpc: '2.0', id, method, ...(params ? { params } : {}) })
    await flush()
    await flush()
    return sent
      .slice(before)
      .find((message) => 'id' in message && message.id === id && !('method' in message)) as
      | { result?: Record<string, unknown>; error?: { code: number; message: string } }
      | undefined
  }
  const notify = (method: string, params?: Record<string, unknown>) =>
    send({ jsonrpc: '2.0', method, ...(params ? { params } : {}) })
  const connect = async () => {
    const answer = await request('ui/initialize', { protocolVersion: '2026-01-26' })
    notify('ui/notifications/initialized')
    await flush()
    return answer
  }
  const advance = async (ms: number) => {
    clock += ms
    for (const timer of timers.filter((entry) => entry.live && entry.at <= clock)) {
      timer.live = false
      timer.run()
    }
    await flush()
  }
  return {
    bridge,
    sent,
    calls,
    send,
    request,
    notify,
    connect,
    advance,
    flush,
    setEngaged: (value: boolean) => {
      engaged = value
    },
    setLinkAnswer: (value: boolean) => {
      linkAnswer = value
    },
    answerRpc: (answer: typeof rpcAnswer) => {
      rpcAnswer = answer
    },
  }
}

const methods = (messages: JsonRpcMessage[]) =>
  messages.flatMap((message) => ('method' in message ? [message.method] : []))

describe('the handshake', () => {
  it('answers ui/initialize with the protocol, host, capabilities and context', async () => {
    const h = harness()
    const answer = await h.request('ui/initialize', { protocolVersion: '2026-01-26' })
    expect(answer?.result).toEqual({
      protocolVersion: '2026-01-26',
      hostInfo: { name: 'openalgo', version: '1' },
      hostCapabilities: {
        openLinks: {},
        logging: {},
        message: { text: {} },
        serverTools: {},
        serverResources: {},
        sandbox: {
          permissions: {},
          csp: { connectDomains: ['https://esm.sh'], resourceDomains: ['https://esm.sh'] },
        },
      },
      hostContext: {
        theme: 'dark',
        containerDimensions: { width: 600, maxHeight: 500 },
        toolInfo: { tool: CALL.tool },
      },
    })
  })

  it('offers no model context updates and answers them as not found', async () => {
    const h = harness()
    const answer = await h.request('ui/initialize', { protocolVersion: '2026-01-26' })
    expect(answer?.result?.hostCapabilities).not.toHaveProperty('updateModelContext')
    h.notify('ui/notifications/initialized')
    const update = await h.request('ui/update-model-context', { content: [] })
    expect(update?.error?.code).toBe(RPC_METHOD_NOT_FOUND)
  })

  it('sends nothing before initialized but the initialize answer, then tool-input once, before tool-result', async () => {
    const h = harness()
    expect(await h.request('ping')).toBeUndefined()
    expect(await h.request('tools/call', { name: 'save_checkpoint' })).toBeUndefined()
    h.notify('ui/notifications/initialized')
    h.bridge.contextChanged({ theme: 'light' })
    expect(h.sent).toEqual([])
    await h.request('ui/initialize', { protocolVersion: '2026-01-26' })
    expect(h.sent).toHaveLength(1)
    expect(await h.request('ping')).toBeUndefined()
    h.notify('ui/notifications/size-changed', { height: 300 })
    h.bridge.contextChanged({ theme: 'dark' })
    expect(h.sent).toHaveLength(1)
    expect(h.calls.heights).toEqual([])
    h.notify('ui/notifications/initialized')
    expect(h.sent.slice(1)).toEqual([
      {
        jsonrpc: '2.0',
        method: 'ui/notifications/tool-input',
        params: { arguments: CALL.input },
      },
      { jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: CALL.result },
      {
        jsonrpc: '2.0',
        method: 'ui/notifications/host-context-changed',
        params: { theme: 'dark' },
      },
    ])
    await h.request('ui/initialize', { protocolVersion: '2026-01-26' })
    h.notify('ui/notifications/initialized')
    expect(
      methods(h.sent).filter((method) => method === 'ui/notifications/tool-input')
    ).toHaveLength(1)
    expect(h.bridge.initialized).toBe(true)
  })

  it('ignores `initialized` that arrives before any initialize answer', async () => {
    const h = harness()
    h.notify('ui/notifications/initialized')
    expect(h.bridge.initialized).toBe(false)
    expect(h.sent).toEqual([])
  })
})

describe('the method table', () => {
  it('answers ping and sends context changes once initialized', async () => {
    const h = harness()
    await h.connect()
    expect((await h.request('ping'))?.result).toEqual({})
    h.bridge.contextChanged({ theme: 'light' })
    expect(h.sent.at(-1)).toEqual({
      jsonrpc: '2.0',
      method: 'ui/notifications/host-context-changed',
      params: { theme: 'light' },
    })
  })

  it('switches to full screen and back when the view asks', async () => {
    const h = harness()
    await h.connect()
    expect((await h.request('ui/request-display-mode', { mode: 'fullscreen' }))?.result).toEqual({
      mode: 'fullscreen',
    })
    expect((await h.request('ui/request-display-mode', { mode: 'inline' }))?.result).toEqual({
      mode: 'inline',
    })
    expect((await h.request('ui/request-display-mode', { mode: 'pip' }))?.error?.code).toBe(
      RPC_INVALID_PARAMS
    )
    expect(h.calls.modes).toEqual(['fullscreen', 'inline'])
  })

  it('goes full screen only after the trader used the view', async () => {
    const h = harness()
    await h.connect()
    h.setEngaged(false)
    expect((await h.request('ui/request-display-mode', { mode: 'fullscreen' }))?.result).toEqual({
      mode: 'inline',
    })
    expect(h.calls.modes).toEqual([])
    h.setEngaged(true)
    expect((await h.request('ui/request-display-mode', { mode: 'fullscreen' }))?.result).toEqual({
      mode: 'fullscreen',
    })
    expect(h.calls.modes).toEqual(['fullscreen'])
  })

  it('refuses methods outside the table with -32601', async () => {
    const h = harness()
    await h.connect()
    for (const method of ['sampling/createMessage', 'ui/unknown', 'openalgo/place_order']) {
      expect((await h.request(method))?.error?.code).toBe(RPC_METHOD_NOT_FOUND)
    }
    expect(h.calls.rpc).toEqual([])
  })

  it("relays the view's server calls, engaged or not, and passes refusals through", async () => {
    const h = harness()
    await h.connect()
    h.setEngaged(false)
    h.answerRpc(async () => ({ content: [{ type: 'text', text: 'saved' }] }))
    const saved = await h.request('tools/call', {
      name: 'save_checkpoint',
      arguments: { id: 'c1' },
    })
    expect(saved?.result).toEqual({ content: [{ type: 'text', text: 'saved' }] })
    expect(h.calls.rpc).toEqual([
      { method: 'tools/call', params: { name: 'save_checkpoint', arguments: { id: 'c1' } } },
    ])
    h.answerRpc(async () => {
      throw { code: RPC_HOST_REFUSED, message: 'save_checkpoint on Draw is blocked in Settings.' }
    })
    const blocked = await h.request('tools/call', { name: 'save_checkpoint' })
    expect(blocked?.error).toEqual({
      code: RPC_HOST_REFUSED,
      message: 'save_checkpoint on Draw is blocked in Settings.',
    })
    expect((await h.request('resources/read', { uri: 'ui://draw/app.html' }))?.error?.code).toBe(
      RPC_HOST_REFUSED
    )
  })

  it('checks the params of a server call before OpenAlgo is asked', async () => {
    const h = harness()
    await h.connect()
    expect((await h.request('tools/call', {}))?.error?.code).toBe(RPC_INVALID_PARAMS)
    expect((await h.request('tools/call', { name: 'x', arguments: [] }))?.error?.code).toBe(
      RPC_INVALID_PARAMS
    )
    expect((await h.request('resources/read', {}))?.error?.code).toBe(RPC_INVALID_PARAMS)
    expect(h.calls.rpc).toEqual([])
  })

  it('clamps the reported height', async () => {
    const h = harness()
    await h.connect()
    h.notify('ui/notifications/size-changed', { height: 5 })
    h.notify('ui/notifications/size-changed', { height: 5_000 })
    h.notify('ui/notifications/size-changed', { height: 321.4 })
    h.notify('ui/notifications/size-changed', { height: 'tall' })
    expect(h.calls.heights).toEqual([APP_FRAME_LIMITS.minHeight, 500, 321])
  })

  it("drops log messages past 50 a minute, and passes the view's teardown request on", async () => {
    const h = harness()
    await h.connect()
    for (let index = 0; index < 60; index += 1) {
      h.notify('notifications/message', { level: 'info', data: index })
    }
    expect(h.calls.logs).toHaveLength(50)
    h.notify('ui/notifications/request-teardown')
    expect(h.calls.teardowns).toBe(1)
  })
})

describe('engagement and limits', () => {
  it('refuses ui/message and ui/open-link without engagement, and does nothing', async () => {
    const h = harness()
    await h.connect()
    h.setEngaged(false)
    const message = await h.request('ui/message', {
      role: 'user',
      content: [{ type: 'text', text: 'hi' }],
    })
    const link = await h.request('ui/open-link', { url: 'https://example.com' })
    expect(message?.error?.code).toBe(RPC_HOST_REFUSED)
    expect(link?.error?.code).toBe(RPC_HOST_REFUSED)
    expect(h.calls.messages).toEqual([])
    expect(h.calls.links).toEqual([])
  })

  it('sends a text message once engaged, at most one per 3 s and ten per 10 minutes', async () => {
    const h = harness()
    await h.connect()
    const say = (text: string) =>
      h.request('ui/message', { role: 'user', content: [{ type: 'text', text }] })
    expect((await say('one'))?.result).toEqual({})
    expect((await say('two'))?.error?.code).toBe(RPC_HOST_REFUSED)
    for (let index = 0; index < 9; index += 1) {
      await h.advance(3_000)
      expect((await say(`more ${index}`))?.result).toEqual({})
    }
    await h.advance(3_000)
    expect((await say('eleventh'))?.error?.code).toBe(RPC_HOST_REFUSED)
    expect(h.calls.messages).toHaveLength(10)
  })

  it('takes text only, 1 to 4,000 characters, as the trader', async () => {
    const h = harness()
    await h.connect()
    const bad = [
      { role: 'assistant', content: [{ type: 'text', text: 'x' }] },
      { role: 'user', content: [] },
      { role: 'user', content: [{ type: 'image', data: 'x' }] },
      { role: 'user', content: [{ type: 'text', text: '   ' }] },
      { role: 'user', content: [{ type: 'text', text: 'x'.repeat(4_001) }] },
    ]
    for (const params of bad) {
      expect((await h.request('ui/message', params))?.error?.code).toBe(RPC_INVALID_PARAMS)
    }
    expect(h.calls.messages).toEqual([])
  })

  it('opens only http(s) links without user info, once the trader agreed, one per 2 s', async () => {
    const h = harness()
    await h.connect()
    for (const url of ['javascript:alert(1)', 'https://user:pw@example.com', 'file:///etc/hosts']) {
      expect((await h.request('ui/open-link', { url }))?.error?.code).toBe(RPC_INVALID_PARAMS)
    }
    expect((await h.request('ui/open-link', { url: 'https://example.com/a' }))?.result).toEqual({})
    expect((await h.request('ui/open-link', { url: 'https://example.com/b' }))?.error?.code).toBe(
      RPC_HOST_REFUSED
    )
    await h.advance(2_000)
    h.setLinkAnswer(false)
    const declined = await h.request('ui/open-link', { url: 'https://example.com/c' })
    expect(declined?.error?.code).toBe(RPC_HOST_REFUSED)
    expect(h.calls.links).toEqual(['https://example.com/a', 'https://example.com/c'])
  })

  it('limits server calls to 10 per 10 s', async () => {
    const h = harness()
    await h.connect()
    for (let index = 0; index < 10; index += 1) {
      expect((await h.request('tools/list'))?.result).toEqual({ content: [] })
    }
    expect((await h.request('tools/list'))?.error?.code).toBe(RPC_HOST_REFUSED)
    await h.advance(10_000)
    expect((await h.request('tools/list'))?.result).toEqual({ content: [] })
  })
})

describe('what is dropped without an answer', () => {
  it("drops messages from any window but the frame's", async () => {
    const h = harness()
    h.send({ jsonrpc: '2.0', id: 1, method: 'ui/initialize', params: {} }, OTHER)
    h.send({ jsonrpc: '2.0', id: 2, method: 'ui/initialize', params: {} }, null)
    await h.flush()
    expect(h.sent).toEqual([])
  })

  it('drops anything that is not a JSON-RPC 2.0 object of at most 1 MB', async () => {
    const h = harness()
    const junk: unknown[] = [
      'ui/initialize',
      null,
      [],
      { id: 1, method: 'ui/initialize' },
      { jsonrpc: '1.0', id: 1, method: 'ui/initialize' },
      { jsonrpc: '2.0', id: {}, method: 'ui/initialize' },
      { jsonrpc: '2.0', id: 1, method: 'ui/initialize', params: [] },
      { jsonrpc: '2.0', id: 1, method: 'ui/initialize', params: { pad: 'x'.repeat(1_000_001) } },
    ]
    for (const data of junk) h.send(data)
    await h.flush()
    expect(h.sent).toEqual([])
  })
})

describe('teardown', () => {
  it('asks the view and resolves when it answers', async () => {
    const h = harness()
    await h.connect()
    const done = h.bridge.teardown()
    const asked = h.sent.at(-1) as { id: string; method: string }
    expect(asked.method).toBe('ui/resource-teardown')
    h.send({ jsonrpc: '2.0', id: asked.id, result: {} })
    await expect(done).resolves.toBeUndefined()
  })

  it('resolves after 1 s when the view never answers, and at once before initialized', async () => {
    const early = harness()
    await expect(early.bridge.teardown()).resolves.toBeUndefined()
    const h = harness()
    await h.connect()
    let resolved = false
    void h.bridge.teardown().then(() => {
      resolved = true
    })
    await h.advance(999)
    expect(resolved).toBe(false)
    await h.advance(1)
    expect(resolved).toBe(true)
  })

  it('goes quiet once disposed', async () => {
    const h = harness()
    await h.connect()
    const before = h.sent.length
    h.bridge.dispose()
    h.bridge.contextChanged({ theme: 'light' })
    await h.request('ping')
    expect(h.sent).toHaveLength(before)
  })
})

describe('openableLink', () => {
  it('keeps http and https without user info, up to 2,048 characters', () => {
    expect(openableLink('https://example.com/a?b=1')).toBe('https://example.com/a?b=1')
    expect(openableLink('http://example.com')).toBe('http://example.com/')
    expect(openableLink(`https://example.com/${'a'.repeat(2_100)}`)).toBeNull()
    expect(openableLink('data:text/html,hi')).toBeNull()
    expect(openableLink(42)).toBeNull()
  })
})

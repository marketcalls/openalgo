import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentMcpApp } from '@/api/agent'
import type { ViewPage } from '@/api/agentApps'
import type { AppCall } from '@/lib/agent/mcpApps/bridge'
import type { AppFrameAdapter } from '@/lib/agent/mcpApps/frameHost'
import { ViewHostContext } from '@/lib/agent/viewScope'
import { customConnector } from '@/test/mcpFixtures'
import { McpAppCard } from './McpAppCard'

const api = vi.hoisted(() => ({
  getViewPage: vi.fn(),
  getViewCall: vi.fn(),
  callViewRpc: vi.fn(),
  getMcpConnectors: vi.fn(),
}))

const mounted = vi.hoisted(() => ({
  adapter: null as AppFrameAdapter | null,
  call: null as AppCall | null,
}))

vi.mock('@/api/agentApps', async (actual) => ({
  ...(await actual<typeof import('@/api/agentApps')>()),
  getViewPage: api.getViewPage,
  getViewCall: api.getViewCall,
  callViewRpc: api.callViewRpc,
}))

vi.mock('@/lib/agent/mcpApps/frameHost', async (actual) => {
  const real = await actual<typeof import('@/lib/agent/mcpApps/frameHost')>()
  return {
    ...real,
    mountAppFrame: (options: Parameters<typeof real.mountAppFrame>[0]) => {
      mounted.adapter = options.adapter
      mounted.call = options.call
      return real.mountAppFrame(options)
    },
  }
})

vi.mock('@/api/agentMcp', async (actual) => ({
  ...(await actual<typeof import('@/api/agentMcp')>()),
  getMcpConnectors: api.getMcpConnectors,
}))

const app: AgentMcpApp = {
  server: 'excalidraw',
  server_title: 'Excalidraw',
  tool: 'create_view',
  tool_title: 'Draw Diagram',
  page: 'b'.repeat(64),
  call: 'c'.repeat(64),
}

const callData = {
  input: { elements: '[]' },
  result: { content: [{ type: 'text', text: 'Diagram displayed' }] },
}

const viewPage: ViewPage = {
  server: 'excalidraw',
  uri: 'ui://excalidraw/mcp-app.html',
  html: '<!doctype html><p>view</p>',
  connect_domains: [],
  resource_domains: ['https://esm.sh'],
  border: true,
  loopback: false,
}

async function askFirst(_chat: number, request: { approval?: { approved: boolean } }) {
  if (request.approval?.approved) {
    return { ok: true, result: { content: [{ type: 'text', text: 'saved' }] } }
  }
  if (request.approval) {
    return { ok: false, status: 403, code: -32000, message: 'The trader did not allow this call.' }
  }
  return {
    ok: false,
    status: 409,
    code: -32000,
    message: 'Ask first',
    approval: { id: 'ap1', tool: 'save_checkpoint', title: 'Excalidraw', arguments: { id: 'c1' } },
  }
}

function card(sendMessage?: (text: string) => boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ViewHostContext.Provider value={{ conversationId: 7, sendMessage }}>
        <McpAppCard app={app} />
      </ViewHostContext.Provider>
    </QueryClientProvider>
  )
}

async function drawn(): Promise<HTMLElement> {
  const button = await screen.findByRole('button', { name: 'Full screen' })
  await waitFor(() => expect(button).toBeEnabled())
  return button
}

describe('a connector view card', () => {
  beforeEach(() => {
    api.getViewPage.mockReset()
    api.callViewRpc.mockReset()
    api.getViewCall.mockReset()
    api.getViewCall.mockResolvedValue(callData)
    mounted.adapter = null
    mounted.call = null
    api.getMcpConnectors.mockReset()
    api.getMcpConnectors.mockResolvedValue({
      servers: [customConnector({ key: 'excalidraw', title: 'Excalidraw' })],
    })
  })

  it("heads the view with the connector's name, a full screen and a report button", async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    card()
    const view = await screen.findByRole('region', { name: 'Excalidraw: Draw Diagram' })
    expect(view).toHaveTextContent('Excalidraw')
    await drawn()
    expect(screen.getByRole('button', { name: 'Report this view' })).toBeInTheDocument()
    expect(api.getViewPage).toHaveBeenCalledWith(7, app.page, expect.anything())
  })

  it("gives the view its call's kept input and result, read by digest", async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    card()
    await drawn()
    expect(api.getViewCall).toHaveBeenCalledWith(7, app.call, expect.anything())
    expect(mounted.call).toMatchObject(callData)
  })

  it('loads the view in a frame with an opaque origin, never the page as a document', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    const { container } = card()
    await drawn()
    const frame = container.querySelector('iframe') as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts allow-forms')
    expect(frame.getAttribute('src')).toBe('/agent/api/apps/frame')
    expect(frame.getAttribute('referrerpolicy')).toBe('no-referrer')
    expect(frame.getAttribute('srcdoc')).toBeNull()
  })

  it('goes full screen and back with its button or Escape', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    const { container } = card()
    const section = () => container.querySelector('[data-mcp-app]') as HTMLElement
    fireEvent.click(await drawn())
    expect(section()).toHaveAttribute('data-mcp-app-mode', 'fullscreen')
    fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }))
    expect(section()).toHaveAttribute('data-mcp-app-mode', 'inline')
    fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(section()).toHaveAttribute('data-mcp-app-mode', 'inline')
  })

  it('says so when the kept page is gone, and offers nothing to reopen', async () => {
    const { ViewPageError } = await import('@/api/agentApps')
    api.getViewPage.mockRejectedValue(new ViewPageError('This view is no longer kept.', true))
    card()
    expect(await screen.findByText('This view is no longer kept.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Full screen' })).toBeDisabled()
  })

  it('asks the trader about one Ask first call at a time and refuses another meanwhile', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    api.callViewRpc.mockImplementation(askFirst)
    card()
    await drawn()
    const adapter = mounted.adapter as AppFrameAdapter
    const first = adapter.callRpc('tools/call', { name: 'save_checkpoint', arguments: {} })
    const dialog = await screen.findByRole('dialog')
    await expect(
      adapter.callRpc('tools/call', { name: 'save_checkpoint', arguments: {} })
    ).rejects.toMatchObject({
      message: 'The trader is still answering another call from this view.',
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Allow once' }))
    await expect(first).resolves.toEqual({ content: [{ type: 'text', text: 'saved' }] })
    expect(api.callViewRpc).toHaveBeenCalledTimes(3)
    expect(api.callViewRpc).toHaveBeenLastCalledWith(
      7,
      expect.objectContaining({ approval: { id: 'ap1', approved: true } })
    )
  })

  it('tells OpenAlgo when the trader declines, so the decision is recorded', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    api.callViewRpc.mockImplementation(askFirst)
    card()
    await drawn()
    const adapter = mounted.adapter as AppFrameAdapter
    const asked = adapter.callRpc('tools/call', { name: 'save_checkpoint', arguments: {} })
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Decline' })
    )
    await expect(asked).rejects.toMatchObject({ message: 'The trader did not allow this call.' })
    expect(api.callViewRpc).toHaveBeenLastCalledWith(
      7,
      expect.objectContaining({ approval: { id: 'ap1', approved: false } })
    )
  })

  it('refuses a call whose approval lapsed without a strip, and shows any other refusal', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    const lapsed = 'That approval is not open for this call any more. The view can ask again.'
    api.callViewRpc.mockImplementation(
      async (chat: number, request: { approval?: { approved: boolean } }) =>
        request.approval?.approved
          ? { ok: false, status: 403, code: -32000, message: lapsed, approvalClosed: true }
          : askFirst(chat, request)
    )
    card()
    await drawn()
    const adapter = mounted.adapter as AppFrameAdapter
    const asked = adapter.callRpc('tools/call', { name: 'save_checkpoint', arguments: {} })
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Allow once' })
    )
    await expect(asked).rejects.toMatchObject({ message: lapsed })
    await act(async () => {})
    expect(screen.queryByText(lapsed)).toBeNull()

    const blocked = 'save_checkpoint on Excalidraw is blocked in Settings.'
    api.callViewRpc.mockResolvedValue({ ok: false, status: 403, code: -32000, message: blocked })
    await expect(
      adapter.callRpc('tools/call', { name: 'save_checkpoint', arguments: {} })
    ).rejects.toMatchObject({ message: blocked })
    expect(await screen.findByText(blocked)).toBeInTheDocument()
  })

  it('asks about one link at a time and refuses another meanwhile', async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    const opened = vi.spyOn(window, 'open').mockReturnValue(null)
    card()
    await drawn()
    const adapter = mounted.adapter as AppFrameAdapter
    const first = adapter.openLink('https://excalidraw.com/')
    const dialog = await screen.findByRole('dialog')
    await expect(adapter.openLink('https://example.com/')).rejects.toMatchObject({
      message: 'The trader is still answering another link from this view.',
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open link' }))
    await first
    expect(opened).toHaveBeenCalledWith('https://excalidraw.com/', '_blank', 'noopener,noreferrer')
    opened.mockRestore()
  })

  it("sends a view's message as from the view, and refuses one while another waits", async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    const sendMessage = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false)
    card(sendMessage)
    await drawn()
    const adapter = mounted.adapter as AppFrameAdapter
    await adapter.sendMessage('Explain this diagram')
    expect(sendMessage).toHaveBeenCalledWith('From Excalidraw: Explain this diagram')
    await expect(adapter.sendMessage('And this one')).rejects.toMatchObject({
      message: 'Another message from a view is waiting for the running turn to end.',
    })
  })

  it("shows no view, and asks for no page, once its connector's views are switched off", async () => {
    api.getViewPage.mockResolvedValue(viewPage)
    api.getMcpConnectors.mockResolvedValue({
      servers: [customConnector({ key: 'excalidraw', title: 'Excalidraw', show_views: false })],
    })
    const { container } = card()
    expect(
      await screen.findByText('Views from Excalidraw are switched off in Settings.')
    ).toBeInTheDocument()
    expect(container.querySelector('iframe')).toBeNull()
    expect(screen.getByRole('button', { name: 'Full screen' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
    expect(api.getViewPage).not.toHaveBeenCalled()
  })
})

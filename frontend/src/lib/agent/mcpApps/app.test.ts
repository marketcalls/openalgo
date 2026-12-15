/**
 * `readMcpApp` is the only way a connector view reaches the chat, and
 * `usedInChat` is what the chat's Used in this session lists.
 */

import { describe, expect, it } from 'vitest'
import type { ToolCall } from '@/api/agent'
import { appToolDefinition, connectorOf, readMcpApp, usedAnything, usedInChat } from './app'

const PAGE = 'a'.repeat(64)

const APP = {
  server: 'excalidraw',
  server_title: 'Excalidraw',
  tool: 'create_view',
  tool_title: 'Draw Diagram',
  page: PAGE,
  input: { elements: '[]' },
  result: { content: [{ type: 'text', text: 'ok' }] },
}

function call(overrides: Partial<ToolCall> = {}): ToolCall {
  return {
    id: 'c1',
    name: 'call_mcp_tool',
    args: { server: 'excalidraw', tool: 'read_me' },
    ok: true,
    ...overrides,
  }
}

describe('readMcpApp', () => {
  it('keeps a view with a connector key and a page digest', () => {
    expect(readMcpApp({ ...APP, type: 'mcp_app', tool_id: 'c1' })).toEqual(APP)
  })

  it('drops a view that names no page of ours or no connector', () => {
    for (const bad of [
      { ...APP, page: '../../etc/passwd' },
      { ...APP, page: PAGE.toUpperCase() },
      { ...APP, server: 'Excalidraw' },
      { ...APP, server: '../x' },
      { ...APP, tool: '' },
      null,
      'mcp_app',
      [APP],
    ]) {
      expect(readMcpApp(bad)).toBeNull()
    }
  })

  it('takes names as plain text and fills what is missing', () => {
    const read = readMcpApp({
      ...APP,
      server_title: 7,
      tool_title: undefined,
      input: [],
      result: 'x',
    })
    expect(read).toMatchObject({
      server_title: 'excalidraw',
      tool_title: 'create_view',
      input: {},
      result: { content: [] },
    })
  })

  it('tells the view the tool it was made for', () => {
    expect(appToolDefinition(APP)).toEqual({
      name: 'create_view',
      title: 'Draw Diagram',
      inputSchema: { type: 'object' },
    })
  })
})

describe('usedInChat', () => {
  it('lists connectors, skills and the web, each once, from finished steps only', () => {
    const used = usedInChat([
      [
        call(),
        call({ id: 'c2', args: { server: 'excalidraw', tool: 'create_view' }, app: APP }),
        call({ id: 'c3', name: 'list_mcp_tools', args: { server: 'nse_bhavcopy' } }),
        call({ id: 'c4', args: { server: 'broken' }, ok: false }),
      ],
      [
        call({ id: 'c5', name: 'get_skill_instructions', args: { skill_name: 'openscript' } }),
        call({ id: 'c6', name: 'WebSearch', args: { query: 'nifty' } }),
        call({ id: 'c7', name: 'get_quotes', args: { symbol: 'SBIN' } }),
      ],
    ])
    expect(used).toEqual({
      connectors: [
        { key: 'excalidraw', title: 'Excalidraw' },
        { key: 'nse_bhavcopy', title: null },
      ],
      skills: ['openscript'],
      web: true,
    })
    expect(usedAnything(used)).toBe(true)
  })

  it('lists nothing for a chat that used nothing', () => {
    const used = usedInChat([[call({ name: 'get_quotes', args: {} })], []])
    expect(usedAnything(used)).toBe(false)
  })

  it("reads a connector step's server from its own tools only", () => {
    expect(connectorOf(call())).toBe('excalidraw')
    expect(connectorOf(call({ name: 'get_quotes' }))).toBeNull()
  })
})

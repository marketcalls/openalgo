import { describe, expect, it } from 'vitest'
import type { ToolCall } from '@/api/agent'
import {
  describeRun,
  describeUsed,
  groupToolSteps,
  humanizeToolName,
  isLoadedStep,
  isMisnamedStep,
  toolStepLabel,
  toolStepName,
} from './toolStepLabel'

const connector = (tool: string, extra: Record<string, unknown> = {}) => ({
  name: 'call_mcp_tool',
  args: { server: 'nse_cm_market', tool, arguments: {}, ...extra },
})

const call = (id: string, name: string, ok?: boolean): ToolCall => ({ id, name, args: {}, ok })

describe('toolStepLabel', () => {
  it('labels a connector call by the tool it ran, whatever page or query it was', () => {
    expect(toolStepLabel(connector('cm_get_equity_stocks'))).toBe('Cm get equity stocks')
    expect(toolStepLabel(connector('cm_get_equity_stocks', { page: 4 }))).toBe(
      'Cm get equity stocks'
    )
    expect(toolStepLabel(connector('getQuotes', { sql: 'SELECT 1 FROM result' }))).toBe(
      'Get quotes'
    )
  })

  it('labels a connector request by the tool it asks for', () => {
    expect(
      toolStepLabel({ name: 'request_mcp_action', args: { server: 's', tool: 'place_order' } })
    ).toBe('Place order')
  })

  it('reads the web tools as what they do, under any engine name', () => {
    for (const name of ['web_search', 'WebSearch', 'mcp__codex__web_search']) {
      expect(toolStepLabel({ name, args: {} })).toBe('Search the web')
    }
    for (const name of ['web_fetch', 'WebFetch']) {
      expect(toolStepLabel({ name, args: {} })).toBe('Open a web page')
    }
  })

  it('reads a question to the trader as asking them, under any engine name', () => {
    for (const name of ['ask_trader', 'mcp__openalgo__ask_trader']) {
      expect(toolStepLabel({ name, args: {} })).toBe('Ask you')
    }
  })

  it('says what listing connector tools is for', () => {
    expect(toolStepLabel({ name: 'list_mcp_tools', args: { server: 's' } })).toBe(
      "Check a connector's tools"
    )
  })

  it('says what looking up tools is for', () => {
    expect(toolStepLabel({ name: 'describe_tools', args: { names: ['get_depth'] } })).toBe(
      'Look up tools'
    )
  })

  it('falls back to a plain instruction when there is no name to read', () => {
    expect(toolStepLabel({ name: 'call_mcp_tool', args: {} })).toBe('Use a tool')
    expect(humanizeToolName('__')).toBe('Use a tool')
  })

  it('splits camel case and separators and drops an engine prefix', () => {
    expect(humanizeToolName('get_option_chain')).toBe('Get option chain')
    expect(humanizeToolName('getOptionChain')).toBe('Get option chain')
    expect(humanizeToolName('mcp__openalgo__get_quotes')).toBe('Get quotes')
  })
})

describe('toolStepName', () => {
  it('names the connector and its tool for a connector call', () => {
    expect(toolStepName(connector('cm_get_equity_stocks'))).toBe(
      'nse_cm_market · cm_get_equity_stocks'
    )
    expect(toolStepName({ name: 'get_quotes', args: {} })).toBe('get_quotes')
  })
})

describe('describeRun', () => {
  it('counts repeats and lists at most three names', () => {
    const tools = [
      connector('cm_get_equity_stocks', { page: 1 }),
      connector('cm_get_equity_stocks', { page: 2 }),
      { name: 'get_quotes', args: {} },
      { name: 'web_search', args: {} },
      { name: 'get_funds', args: {} },
      { name: 'get_positions', args: {} },
    ]
    expect(describeRun(tools)).toBe(
      '6 steps · Cm get equity stocks ×2, Get quotes, Search the web +2 more'
    )
  })
})

describe('groupToolSteps', () => {
  it('folds calls that succeeded in a row and leaves the rest on their own', () => {
    const items = groupToolSteps([
      call('a', 'get_quotes', true),
      call('b', 'get_funds', true),
      call('c', 'place_order', false),
      call('d', 'get_positions', true),
      call('e', 'get_orderbook'),
    ])
    expect(items.map((item) => (item.kind === 'run' ? item.id : item.tool.id))).toEqual([
      'run:a',
      'c',
      'd',
      'e',
    ])
  })

  it("puts a connector's view in place of its call, with that connector's calls just before it", () => {
    const app = {
      server: 'excalidraw',
      server_title: 'Excalidraw',
      tool: 'create_view',
      tool_title: 'Draw Diagram',
      page: 'a'.repeat(64),
      input: {},
      result: { content: [] },
    }
    const reach = (id: string, server: string, tool: string): ToolCall => ({
      id,
      name: 'call_mcp_tool',
      args: { server, tool },
      ok: true,
    })
    const items = groupToolSteps([
      call('q', 'get_quotes', true),
      reach('o', 'other', 'x'),
      reach('r', 'excalidraw', 'read_me'),
      reach('s', 'excalidraw', 'read_me'),
      { ...reach('v', 'excalidraw', 'create_view'), app },
      { ...reach('w', 'excalidraw', 'create_view'), app, ok: false },
    ])
    expect(items.map((item) => item.kind)).toEqual(['run', 'app', 'step'])
    const [run, view] = items
    expect(run.kind === 'run' && run.tools.map((tool) => tool.id)).toEqual(['q', 'o'])
    expect(view.kind === 'app' && view.used.map((tool) => tool.id)).toEqual(['r', 's'])
    expect(view.kind === 'app' && view.app.tool).toBe('create_view')
  })
})

describe('describeUsed', () => {
  it("names the connector and each tool once: 'Used Excalidraw: Read me'", () => {
    const readMe = connector('read_me')
    expect(describeUsed('Excalidraw', [readMe, readMe])).toBe('Used Excalidraw: Read me')
  })
})

describe('isLoadedStep', () => {
  it('is a call that only loaded the schema, never a success or a plain failure', () => {
    expect(isLoadedStep({ ok: false, loaded: true })).toBe(true)
    expect(isLoadedStep({ ok: false })).toBe(false)
    expect(isLoadedStep({ ok: true, loaded: true })).toBe(false)
    expect(isLoadedStep({ loaded: true })).toBe(false)
  })
})

describe('isMisnamedStep', () => {
  it('is a call the engine had no tool by that name for, never a success or a plain failure', () => {
    expect(isMisnamedStep({ ok: false, misnamed: true })).toBe(true)
    expect(isMisnamedStep({ ok: false })).toBe(false)
    expect(isMisnamedStep({ ok: true, misnamed: true })).toBe(false)
    expect(isMisnamedStep({ misnamed: true })).toBe(false)
  })
})

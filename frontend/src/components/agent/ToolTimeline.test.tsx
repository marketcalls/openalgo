import { describe, expect, it } from 'vitest'
import type { ToolCall } from '@/api/agent'
import { render, screen } from '@/test/test-utils'
import { ToolTimeline, toolLabel } from './ToolTimeline'

describe('toolLabel', () => {
  it.each<[string, Pick<ToolCall, 'name' | 'args'>, string, string | null]>([
    [
      'a search names its query',
      { name: 'web_search', args: { query: ' nifty 52 week high ' } },
      'Searched the web',
      'nifty 52 week high',
    ],
    ['a search with no query', { name: 'web_search', args: {} }, 'Searched the web', null],
    [
      'a page read names its site',
      { name: 'web_fetch', args: { url: 'https://www.nseindia.com/market-data/live' } },
      'Fetched a page',
      'nseindia.com',
    ],
    [
      'an address that is not a URL',
      { name: 'web_fetch', args: { url: 'not a url' } },
      'Fetched a page',
      null,
    ],
    ['any other tool', { name: 'get_option_chain', args: {} }, 'Get option chain', null],
  ])('%s', (_name, tool, label, detail) => {
    expect(toolLabel(tool)).toEqual({ label, detail })
  })
})

describe('ToolTimeline', () => {
  it('shows a running search as what it is doing', () => {
    render(
      <ToolTimeline tools={[{ id: 'ws-1', name: 'web_search', args: { query: 'nifty' } }]} />
    )
    expect(screen.getByText('Searched the web: nifty')).toBeInTheDocument()
  })

  it('counts finished calls', () => {
    render(
      <ToolTimeline
        tools={[
          { id: 'ws-1', name: 'web_search', args: { query: 'nifty' }, ok: true, duration: 1 },
          { id: 'wf-1', name: 'web_fetch', args: { url: 'https://example.com/' }, ok: true },
        ]}
      />
    )
    expect(screen.getByText('2 tool calls')).toBeInTheDocument()
  })
})

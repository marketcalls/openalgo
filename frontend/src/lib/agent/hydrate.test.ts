/**
 * What a reloaded conversation must still show.
 *
 * The first test is the defect itself: usage is written into the message's
 * notices sidecar by `_TurnRecorder.sidecar()` in `blueprints/agent.py` and
 * nowhere else, so a hydration that copies `content` and `tools` and leaves the
 * sidecar packed produces a thread whose turns show no tokens and no cost, and
 * a header total that counts only what streamed since the page loaded. Without
 * this test that failure looks identical to a conversation that genuinely cost
 * nothing.
 */

import { describe, expect, it } from 'vitest'
import type { ChatMessage, InboxItem } from '@/api/agent'
import { sumUsage } from '@/components/agent/UsageBadge'
import { hydrateMessages } from './hydrate'
import { OPENUI_VIZ } from './viz'

function storedMessage(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 1,
    conversation_id: 7,
    role: 'assistant',
    content: 'Answered.',
    tools: [],
    notices: [],
    created_at: '2026-01-01T00:00:00+00:00',
    ...overrides,
  }
}

const USAGE = {
  type: 'usage' as const,
  input_tokens: 1200,
  output_tokens: 300,
  total_tokens: 1500,
  cached_tokens: 100,
  reasoning_tokens: 40,
  cost_usd: 0.0123,
  model: 'gpt-4o-mini',
  ttft_ms: 480,
}

describe('hydrateMessages', () => {
  it('names the quick model that answered a stored turn', () => {
    const [quick] = hydrateMessages([
      storedMessage({ notices: [{ type: 'quick_model', model: 'Claude Haiku 5.5' }] }),
    ])
    const [chosen] = hydrateMessages([storedMessage({ id: 2 })])

    expect(quick.quickModel).toBe('Claude Haiku 5.5')
    expect(chosen.quickModel).toBeNull()
  })

  it('names the backup model that answered for the engine, and why', () => {
    const [backup] = hydrateMessages([
      storedMessage({
        notices: [
          { type: 'backup_model', model: 'GPT Test', reason: 'Claude Code is signed out.' },
        ],
      }),
    ])
    const [engine] = hydrateMessages([storedMessage({ id: 2 })])

    expect(backup.backup).toEqual({ model: 'GPT Test', reason: 'Claude Code is signed out.' })
    expect(engine.backup).toBeNull()
  })

  it('keeps the questions a stored turn asked', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          {
            type: 'question',
            id: 'q_1',
            questions: [{ question: 'Which expiry?', options: [{ label: 'Weekly' }] }],
          },
        ],
      }),
    ])

    expect(message.questions).toEqual([
      { id: 'q_1', questions: [{ question: 'Which expiry?', options: [{ label: 'Weekly' }] }] },
    ])
  })

  it('carries a stored turn usage onto the message and into the total', () => {
    const [message] = hydrateMessages([storedMessage({ notices: [USAGE] })])

    expect(message.usage).toEqual({
      input_tokens: 1200,
      output_tokens: 300,
      total_tokens: 1500,
      cached_tokens: 100,
      reasoning_tokens: 40,
      cost_usd: 0.0123,
      model: 'gpt-4o-mini',
      ttft_ms: 480,
    })

    const totals = sumUsage([message.usage])
    expect(totals.turns).toBe(1)
    expect(totals.totalTokens).toBe(1500)
    expect(totals.costUsd).toBeCloseTo(0.0123)
    expect(totals.hasUnpricedTurn).toBe(false)
  })

  it('keeps an unpriced turn unknown rather than free', () => {
    const [message] = hydrateMessages([storedMessage({ notices: [{ ...USAGE, cost_usd: null }] })])

    expect(message.usage?.cost_usd).toBeNull()
    expect(sumUsage([message.usage]).hasUnpricedTurn).toBe(true)
  })

  // The defect this guards is the same shape as the first test in this file and
  // is invisible in exactly the same way. `toUsage` rebuilds the usage field by
  // field, so a field it does not name is dropped on reload: a turn that ran on
  // a ChatGPT plan would come back looking like a turn on a model nobody has
  // priced, and the badge would render a dash meaning "unknown" for a turn
  // whose price is perfectly well known to be nothing extra.
  it('carries the billing path of a plan turn through a reload', () => {
    const [message] = hydrateMessages([
      storedMessage({ notices: [{ ...USAGE, cost_usd: null, billing: 'subscription' }] }),
    ])

    expect(message.usage?.billing).toBe('subscription')
    expect(message.usage?.cost_usd).toBeNull()
    expect(message.usage?.total_tokens).toBe(1500)
  })

  it('counts a plan turn as covered rather than as unpriced', () => {
    const [onPlan] = hydrateMessages([
      storedMessage({ notices: [{ ...USAGE, cost_usd: null, billing: 'subscription' }] }),
    ])
    const [metered] = hydrateMessages([storedMessage({ id: 2, notices: [USAGE] })])

    const totals = sumUsage([onPlan.usage, metered.usage])
    expect(totals.subscriptionTurns).toBe(1)
    // The metered turn had a price, and the plan turn never had one to miss, so
    // the total is exact rather than a floor.
    expect(totals.hasUnpricedTurn).toBe(false)
    expect(totals.costUsd).toBeCloseTo(0.0123)
    expect(totals.totalTokens).toBe(3000)
  })

  it('carries a metered turn billing through too', () => {
    const [message] = hydrateMessages([
      storedMessage({ notices: [{ ...USAGE, billing: 'metered' }] }),
    ])

    expect(message.usage?.billing).toBe('metered')
    expect(sumUsage([message.usage]).subscriptionTurns).toBe(0)
  })

  it('carries an engine turn billing through a reload', () => {
    const [message] = hydrateMessages([
      storedMessage({ notices: [{ ...USAGE, cost_usd: null, billing: 'engine' }] }),
    ])

    expect(message.usage?.billing).toBe('engine')
    const totals = sumUsage([message.usage])
    expect(totals.engineTurns).toBe(1)
    expect(totals.hasUnpricedTurn).toBe(false)
  })

  // A row written before the field existed, and a row written by something that
  // put an unrecognised value there. Neither may be read as a plan turn: saying
  // a turn was covered by a subscription when nobody said so is the reading
  // that costs somebody money.
  it('leaves billing unset for an older row, and refuses an unknown value', () => {
    const [older] = hydrateMessages([storedMessage({ notices: [USAGE] })])
    expect(older.usage?.billing).toBeUndefined()
    expect('billing' in (older.usage ?? {})).toBe(false)

    const [odd] = hydrateMessages([
      storedMessage({
        notices: [{ ...USAGE, billing: 'free' as unknown as 'metered' }],
      }),
    ])
    expect(odd.usage?.billing).toBeUndefined()
    expect(sumUsage([odd.usage]).subscriptionTurns).toBe(0)
  })

  it('splits the sidecar into notices, visualizations and prose', () => {
    const [message] = hydrateMessages([
      storedMessage({
        content: 'Here is the position book.',
        tools: [
          { id: 'call-1', name: 'get_positions', args: { exchange: 'NSE' }, ok: true },
          {
            id: 'call-2',
            name: 'save_flow',
            args: {},
            ok: true,
            writes: true,
            failed: true,
            reason: 'The flow could not be written.',
          },
        ],
        notices: [
          { type: 'notice', level: 'warning', message: 'Trading is disabled.' },
          { type: 'error', message: 'The provider timed out.', kind: 'provider' },
          { type: 'ui', content: 'root = Col([])' },
        ],
      }),
    ])

    expect(message.role).toBe('assistant')
    expect(message.content).toBe('Here is the position book.')
    expect(message.tools).toHaveLength(2)
    expect(message.tools[0].ok).toBe(true)
    expect(message.tools.map((tool) => tool.writes)).toEqual([undefined, true])
    expect(message.tools.map((tool) => [tool.failed, tool.reason])).toEqual([
      [undefined, undefined],
      [true, 'The flow could not be written.'],
    ])
    expect(message.viz).toEqual([
      {
        kind: OPENUI_VIZ,
        spec: { markup: 'root = Col([])' },
        title: '',
        source: '',
        at: 'Here is the position book.'.length,
      },
    ])
    expect(message.notices).toEqual([
      { level: 'warning', message: 'Trading is disabled.' },
      { level: 'error', message: 'The provider timed out.' },
    ])
    expect(message.streaming).toBe(false)
  })

  it('keeps a stored step that ran nothing grey after a reload', () => {
    const [message] = hydrateMessages([
      storedMessage({
        tools: [
          { id: 'a', name: 'read_ui_guide', ok: false, misnamed: true, result: 'Nothing ran.' },
          { id: 'b', name: 'get_depth', ok: false, loaded: true, result: '{}' },
          { id: 'c', name: 'get_quote', ok: false, result: 'Refused.' },
          { id: 'd', name: 'place_order', ok: false, declined: true, result: 'Declined.' },
        ],
      }),
    ])

    expect(message.tools.map((tool) => [tool.misnamed, tool.loaded, tool.declined])).toEqual([
      [true, undefined, undefined],
      [undefined, true, undefined],
      [undefined, undefined, undefined],
      [undefined, undefined, true],
    ])
  })

  it('restores each stored view in the order it was drawn, with the values picked in it', () => {
    const [message] = hydrateMessages([
      storedMessage({
        content: 'Two views.',
        notices: [
          { type: 'ui', content: 'root = Col([a])', view: 'aaaaaaaaaaaa', state: { $tf: '5m' } },
          { type: 'viz', kind: 'plotly', spec: {}, title: '', source: '' },
          { type: 'ui', content: 'root = Col([b])', view: 'bbbbbbbbbbbb' },
        ],
      }),
    ])

    expect(message.viz.map((entry) => entry.kind)).toEqual([OPENUI_VIZ, 'plotly', OPENUI_VIZ])
    expect(message.viz[0].spec).toEqual({
      markup: 'root = Col([a])',
      view: 'aaaaaaaaaaaa',
      state: { $tf: '5m' },
    })
    expect(message.viz[2].spec).toEqual({ markup: 'root = Col([b])', view: 'bbbbbbbbbbbb' })
  })

  it('restores a stored chart as the same item the live frame produced', () => {
    // `_TurnRecorder` stores the frame dict verbatim, which is what lets one
    // renderer branch serve a chart that is streaming and the same chart after
    // a reload. Without this a conversation loses every chart it drew.
    const spec = { engine: '2d', data: [{ type: 'bar' }] }
    const [message] = hydrateMessages([
      storedMessage({
        content: 'Open interest peaks at 24000.',
        notices: [
          {
            type: 'viz',
            kind: 'plotly',
            spec,
            title: 'NIFTY 08SEP26 open interest by strike',
            source: 'option_chain_service',
          },
          { type: 'ui', content: 'root = Col([])' },
        ],
      }),
    ])

    expect(message.viz.map((entry) => entry.kind)).toEqual(['plotly', OPENUI_VIZ])
    expect(message.viz[0].spec).toEqual(spec)
    expect(message.viz[0].title).toBe('NIFTY 08SEP26 open interest by strike')
    expect(message.viz[0].source).toBe('option_chain_service')
    // A stored turn has no record of how much prose had been written when the
    // frame arrived, so every chart is anchored at the end of the answer.
    expect(message.viz[0].at).toBe(message.content.length)
  })

  it('drops a stored viz entry whose spec is not an object', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          {
            type: 'viz',
            kind: 'candles',
            spec: null,
            title: null,
            source: null,
          } as unknown as ChatMessage['notices'][number],
        ],
      }),
    ])

    expect(message.viz).toHaveLength(1)
    expect(message.viz[0].spec).toEqual({})
    expect(message.viz[0].title).toBe('')
  })

  it('re-offers a confirmation only on the newest message', () => {
    const confirm = {
      type: 'confirm' as const,
      run_id: 'run-1',
      session_id: 'session-1',
      requirements: [
        {
          id: 'req-1',
          tool_call_id: 'call-1',
          tool_name: 'place_order',
          args: { symbol: 'INFY' },
          kind: 'confirmation' as const,
        },
      ],
    }

    // Decided: the resumed run was persisted as the message after it.
    const decided = hydrateMessages([
      storedMessage({ id: 1, notices: [confirm] }),
      storedMessage({ id: 2, content: 'Order placed.' }),
    ])
    expect(decided[0].pending).toBeNull()

    // Still parked: nothing follows it, and agno's own store still holds the
    // requirement, so the operator can still answer it after a reload.
    const parked = hydrateMessages([storedMessage({ id: 1, notices: [confirm] })])
    expect(parked[0].pending).toEqual({
      runId: 'run-1',
      sessionId: 'session-1',
      requirements: confirm.requirements,
      level: null,
    })
  })

  it('offers a confirmation again only while its approval is open, wherever it sits', () => {
    const confirm = {
      type: 'confirm' as const,
      run_id: 'run-1',
      session_id: 'session-1',
      requirements: [],
    }
    const open = {
      kind: 'approval',
      run_id: 'run-1',
      card: { source: 'api' },
    } as unknown as InboxItem
    const rows = [
      storedMessage({ id: 1, notices: [confirm] }),
      storedMessage({ id: 2, content: 'A report.' }),
    ]

    expect(hydrateMessages(rows, [open])[0].pending?.runId).toBe('run-1')
    expect(hydrateMessages(rows.slice(0, 1), [])[0].pending).toBeNull()
    expect(hydrateMessages(rows, [{ ...open, card: { source: 'engine' } }])[0].pending).toBeNull()
  })

  it("reads a routine's report: its routine, time and run, and the question it asked", () => {
    const [report] = hydrateMessages([
      storedMessage({
        content: 'NIFTY gapped up 1.2%.',
        notices: [
          {
            type: 'report',
            routine_id: 4,
            routine: 'Gap scan',
            run_id: 9,
            run_chat: 31,
            at: '2026-12-07T03:51:10+00:00',
            question: 'Widen the band to 3%?',
            item: 'run-9',
          },
        ],
      }),
    ])

    expect(report.report).toMatchObject({ routine: 'Gap scan', runId: 9, runChat: 31 })
    expect(report.questions).toEqual([
      { id: 'run-9', questions: [{ question: 'Widen the band to 3%?', options: [] }] },
    ])
  })

  it('survives a row whose sidecar is missing fields', () => {
    const [message] = hydrateMessages([
      storedMessage({
        content: null as unknown as string,
        tools: null as unknown as ChatMessage['tools'],
        notices: [
          { type: 'notice', level: 'nonsense' as never, message: null as unknown as string },
          { type: 'usage', cost_usd: 'free' } as unknown as ChatMessage['notices'][number],
        ],
      }),
    ])

    expect(message.content).toBe('')
    expect(message.tools).toEqual([])
    expect(message.notices).toEqual([{ level: 'info', message: '' }])
    expect(message.usage?.total_tokens).toBe(0)
    expect(message.usage?.cost_usd).toBeNull()
  })

  it('puts back the files a question carried, and no bytes', () => {
    const [message] = hydrateMessages([
      storedMessage({
        role: 'user',
        content: 'What is wrong with this chart?',
        notices: [
          {
            type: 'attachments',
            items: [
              { name: 'chart.png', kind: 'image', mime: 'image/png', size: 2584, digest: 'bd42' },
              { name: 'book.csv', kind: 'text', mime: 'text/plain', size: 30, digest: 'cb01' },
              { name: 'q3.pdf', kind: 'pdf', mime: 'application/pdf', size: 900, digest: 'aa01' },
            ],
          },
        ],
      }),
    ])

    // The same chips the composer showed, rebuilt from metadata alone: the
    // server stores what a file was and never its content.
    expect(message.attachments).toEqual([
      { name: 'chart.png', kind: 'image', mime: 'image/png', size: 2584 },
      { name: 'book.csv', kind: 'text', mime: 'text/plain', size: 30 },
      { name: 'q3.pdf', kind: 'pdf', mime: 'application/pdf', size: 900 },
    ])
    expect(message.content).toBe('What is wrong with this chart?')
  })

  it('reads an attachment entry defensively, like every other stored field', () => {
    const [message] = hydrateMessages([
      storedMessage({
        role: 'user',
        notices: [
          {
            type: 'attachments',
            items: [{ name: null, kind: 'video', size: 'big' }],
          } as unknown as ChatMessage['notices'][number],
        ],
      }),
    ])

    // An unknown kind is text, which renders a label rather than trying to
    // show a picture that was never stored.
    expect(message.attachments).toEqual([{ name: '', kind: 'text', mime: '', size: 0 }])
  })

  it('gives a user turn the user role and a stable id', () => {
    const messages = hydrateMessages([
      storedMessage({ id: 4, role: 'user', content: 'What are my positions?' }),
      storedMessage({ id: 5 }),
    ])

    expect(messages[0].role).toBe('user')
    expect(messages[0].id).toBe('stored-4')
    expect(messages[1].id).toBe('stored-5')
    // Re-opening the same conversation must produce the same keys.
    expect(hydrateMessages([storedMessage({ id: 4 })])[0].id).toBe('stored-4')
  })
})

const ENGINE_REQUEST = {
  type: 'engine_request' as const,
  run_id: 'run-1',
  request_id: 'req-1',
  kind: 'order' as const,
  tool: 'place_order',
  server: null,
  args: { symbol: 'SBIN', exchange: 'NSE', quantity: 1 },
  summary: 'Buy 1 SBIN on NSE at market (MIS).',
  missing: [],
  expires_at: 1_800_000_300,
}

function resolvedNotice(
  requestId: string,
  decision: 'allow' | 'deny',
  source: 'user' | 'timeout' | 'disconnect' | 'turn_end'
): ChatMessage['notices'][number] {
  return {
    type: 'engine_request_resolved',
    run_id: 'run-1',
    request_id: requestId,
    decision,
    source,
  }
}

describe('hydrateMessages engine requests', () => {
  it('shows a request with no stored outcome as expired, never live', () => {
    const [message] = hydrateMessages([
      storedMessage({ content: 'Placing it.', notices: [ENGINE_REQUEST] }),
    ])

    expect(message.streaming).toBe(false)
    expect(message.engineRequests).toEqual([
      {
        request: {
          run_id: 'run-1',
          request_id: 'req-1',
          kind: 'order',
          tool: 'place_order',
          server: null,
          args: { symbol: 'SBIN', exchange: 'NSE', quantity: 1 },
          summary: 'Buy 1 SBIN on NSE at market (MIS).',
          missing: [],
          expires_at: 1_800_000_300,
          paper: false,
          level: null,
        },
        outcome: { status: 'ended' },
        at: 'Placing it.'.length,
        vizBefore: 0,
      },
    ])
  })

  it('shows each request with its own stored outcome', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          ENGINE_REQUEST,
          resolvedNotice('req-1', 'allow', 'user'),
          { ...ENGINE_REQUEST, request_id: 'req-2' },
          resolvedNotice('req-2', 'deny', 'timeout'),
          { ...ENGINE_REQUEST, request_id: 'req-3' },
        ],
      }),
    ])

    expect(message.engineRequests.map((item) => item.outcome)).toEqual([
      { status: 'resolved', decision: 'allow', source: 'user' },
      { status: 'resolved', decision: 'deny', source: 'timeout' },
      { status: 'ended' },
    ])
  })

  it('keeps a request expired when its stored outcome is not one it knows', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          ENGINE_REQUEST,
          {
            ...resolvedNotice('req-1', 'allow', 'user'),
            source: 'operator',
          } as unknown as ChatMessage['notices'][number],
        ],
      }),
    ])

    expect(message.engineRequests[0].outcome).toEqual({ status: 'ended' })
  })

  it('reads a connector request defensively, like every other stored field', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          {
            type: 'engine_request',
            request_id: 'req-9',
            kind: 'connector',
            tool: 'request_mcp_action',
            server: 'acme',
            args: 'not an object',
            missing: ['arguments', 7],
          } as unknown as ChatMessage['notices'][number],
        ],
      }),
    ])

    expect(message.engineRequests[0].request).toEqual({
      run_id: '',
      request_id: 'req-9',
      kind: 'connector',
      tool: 'request_mcp_action',
      server: 'acme',
      args: {},
      summary: '',
      missing: ['arguments'],
      expires_at: 0,
      paper: false,
      level: null,
    })
  })

  it('still ignores a notice type it does not know', () => {
    const [message] = hydrateMessages([
      storedMessage({
        notices: [
          { type: 'engine_hint', text: 'later' } as unknown as ChatMessage['notices'][number],
          ENGINE_REQUEST,
        ],
      }),
    ])

    expect(message.notices).toEqual([])
    expect(message.engineRequests).toHaveLength(1)
  })
})

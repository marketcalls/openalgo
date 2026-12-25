import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineRequest } from '@/api/agent'
import {
  type AgentEngineRequest,
  type EngineRequestOutcome,
  readEngineRequest,
  withResolution,
} from '@/lib/agent/engineRequests'
import { createAgentMessage } from '@/lib/agent/useAgentStream'
import type { AppMode } from '@/stores/themeStore'
import { darkVariantSelector } from '@/test/darkVariant'
import { customConnector, listingOf } from '@/test/mcpFixtures'
import { EngineRequestCard } from './EngineRequestCard'
import { Message } from './Message'

const client = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
const mcp = vi.hoisted(() => ({ getMcpConnectors: vi.fn() }))
const theme = vi.hoisted(() => ({ appMode: 'live' as AppMode }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

vi.mock('@/stores/themeStore', () => ({
  useThemeStore: <T,>(select: (state: { appMode: AppMode }) => T) => select(theme),
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...mcp,
}))

const ROUTE = '/agent/api/chat/run-1/requests/req-1'
const SUMMARY = 'Buy 1 SBIN on NSE at market (MIS).'
const LIVE_WARNING = 'Analyzer mode is off. An approved order goes to your broker account.'

function engineRequest(
  overrides: Partial<EngineRequest> = {},
  outcome: EngineRequestOutcome = { status: 'pending' }
): AgentEngineRequest {
  return {
    request: {
      run_id: 'run-1',
      request_id: 'req-1',
      kind: 'order',
      tool: 'place_order',
      server: null,
      args: { symbol: 'SBIN', exchange: 'NSE', quantity: 1, pricetype: 'MARKET', product: 'MIS' },
      summary: SUMMARY,
      missing: [],
      expires_at: Date.now() / 1000 + 300,
      paper: false,
      level: null,
      ...overrides,
    },
    outcome,
    at: 0,
    vizBefore: 0,
  }
}

function withQuery(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

function renderCard(item: AgentEngineRequest, live = true) {
  return withQuery(<EngineRequestCard item={item} live={live} />)
}

function approve() {
  return screen.getByRole('button', { name: 'Approve' })
}

function reject() {
  return screen.getByRole('button', { name: 'Reject' })
}

beforeEach(() => {
  client.post.mockReset()
  mcp.getMcpConnectors.mockReset()
  mcp.getMcpConnectors.mockResolvedValue(listingOf([customConnector({ enabled: true })]))
  theme.appMode = 'live'
})

afterEach(() => {
  vi.useRealTimers()
})

describe('the engine request card', () => {
  it('shows the summary and the order exactly as the server sent it', () => {
    renderCard(engineRequest())

    expect(screen.getByText(SUMMARY)).toBeInTheDocument()
    expect(screen.getByText('place_order')).toBeInTheDocument()
    expect(screen.getByText(/"symbol": "SBIN"/)).toBeInTheDocument()
    expect(screen.getByText('This turn is waiting for your approval.')).toBeInTheDocument()
  })

  it('posts allow to the request route on Approve and opens no stream', async () => {
    const user = userEvent.setup()
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'allow' } })
    renderCard(engineRequest())

    await user.click(approve())

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'allow' })
    expect(await screen.findByText('Approved. The result follows below.')).toBeInTheDocument()
    expect(approve()).toBeDisabled()
    expect(reject()).toBeDisabled()
    expect(fetchSpy).not.toHaveBeenCalled()
    fetchSpy.mockRestore()
  })

  it('posts deny to the request route on Reject', async () => {
    const user = userEvent.setup()
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'deny' } })
    renderCard(engineRequest())

    await user.click(reject())

    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'deny' })
    expect(await screen.findByText('Rejected.')).toBeInTheDocument()
    expect(approve()).toBeDisabled()
  })

  it('turns both buttons off while the answer is on its way', async () => {
    const user = userEvent.setup()
    client.post.mockReturnValue(new Promise(() => {}))
    renderCard(engineRequest())

    await user.click(approve())

    expect(screen.getByText('Sending your answer.')).toBeInTheDocument()
    expect(approve()).toBeDisabled()
    expect(reject()).toBeDisabled()
  })

  it('cannot be approved while details are missing, and can still be rejected', () => {
    renderCard(engineRequest({ missing: ['quantity'] }))

    expect(approve()).toBeDisabled()
    expect(reject()).toBeEnabled()
    expect(screen.getByText(/Some details did not arrive \(quantity\)/)).toBeInTheDocument()
  })

  it('counts down in minutes and seconds and reaches Expired', () => {
    vi.useFakeTimers()
    vi.setSystemTime(1_800_000_000_000)
    renderCard(engineRequest({ expires_at: 1_800_000_000 + 63 }))

    expect(screen.getByText('Expires in 1:03')).toBeInTheDocument()
    act(() => {
      vi.advanceTimersByTime(60_000)
    })
    expect(screen.getByText('Expires in 0:03')).toBeInTheDocument()
    act(() => {
      vi.advanceTimersByTime(3_000)
    })

    expect(screen.getByText('Expired.')).toBeInTheDocument()
    expect(approve()).toBeDisabled()
    expect(reject()).toBeDisabled()
  })

  it('warns that an approved order goes to the broker when analyzer mode is off', () => {
    theme.appMode = 'live'
    renderCard(engineRequest())

    expect(screen.getByText(LIVE_WARNING)).toBeInTheDocument()
  })

  it('says the order of a paper bot goes to the sandbox, not the broker, on a live platform', () => {
    theme.appMode = 'live'
    renderCard(engineRequest({ paper: true }))

    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
    expect(
      screen.getByText('This bot trades on paper. An approved order goes to the sandbox.')
    ).toBeInTheDocument()
  })

  it('does not warn in analyzer mode', () => {
    theme.appMode = 'analyzer'
    renderCard(engineRequest())

    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
  })

  it('shows a connector call the way the confirm card does, with no order warning', async () => {
    renderCard(
      engineRequest({
        kind: 'connector',
        tool: 'request_mcp_action',
        server: 'acme',
        args: { server: 'acme', tool: 'save_note', arguments: { title: 'Nifty view' } },
        summary: 'Send save_note to Acme research.',
      })
    )

    expect(await screen.findByText('Send a request to Acme research')).toBeInTheDocument()
    expect(screen.getByText('save_note')).toBeInTheDocument()
    expect(screen.getByText(/"title": "Nifty view"/)).toBeInTheDocument()
    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
  })

  it('says a request was already answered on a 409, and keeps both buttons off', async () => {
    const user = userEvent.setup()
    client.post.mockRejectedValue({
      response: {
        status: 409,
        data: { status: 'error', message: 'This request was already answered' },
      },
    })
    renderCard(engineRequest())

    await user.click(approve())

    expect(await screen.findByText('This request was already answered.')).toBeInTheDocument()
    expect(approve()).toBeDisabled()
    expect(reject()).toBeDisabled()
  })

  it('shows any other failure and lets the trader answer again', async () => {
    const user = userEvent.setup()
    client.post.mockRejectedValueOnce({
      response: {
        status: 500,
        data: { status: 'error', message: 'OpenAlgo could not record your answer. Try again.' },
      },
    })
    client.post.mockResolvedValueOnce({ data: { status: 'success', decision: 'deny' } })
    renderCard(engineRequest())

    await user.click(approve())

    expect(
      await screen.findByText('OpenAlgo could not record your answer. Try again.')
    ).toBeInTheDocument()
    expect(approve()).toBeEnabled()
    expect(reject()).toBeEnabled()

    await user.click(reject())

    expect(await screen.findByText('Rejected.')).toBeInTheDocument()
    expect(screen.queryByText('OpenAlgo could not record your answer. Try again.')).toBeNull()
  })

  it.each([
    ['allow', 'user', 'Approved. The result follows below.'],
    [
      'allow',
      'routine',
      'Approved by its routine, which trades on its own. The result follows below.',
    ],
    ['deny', 'user', 'Rejected.'],
    ['deny', 'timeout', 'Expired after five minutes without an answer.'],
    ['deny', 'disconnect', 'Declined because the page closed.'],
    ['deny', 'turn_end', 'Declined because the reply ended.'],
    [
      'deny',
      'asked',
      'Declined because the bot asked you a question first: your answer may change it.',
    ],
  ] as const)('reads %s from %s as a plain sentence, with no buttons', (decision, source, sentence) => {
    renderCard(engineRequest({}, { status: 'resolved', decision, source }))

    expect(screen.getByText(sentence)).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
  })

  it('reads a request whose turn ended unanswered as expired, with no buttons', () => {
    renderCard(engineRequest({}, { status: 'ended' }))

    expect(screen.getByText('Expired.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('offers no answer once the turn has stopped streaming', () => {
    renderCard(engineRequest(), false)

    expect(screen.getByText('Expired.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })
})

describe('a routine request from an engine', () => {
  const CODE = "print('the close')\n"
  const ORDERS_ON = 'Its code places orders without asking you: Places orders is on.'

  function codeRequest(): AgentEngineRequest {
    return engineRequest({
      kind: 'confirmation',
      tool: 'routine_code',
      args: {
        code: CODE,
        routine: 0,
        name: 'Close report',
        task: '',
        kind: 'code',
        when: 'weekdays at 15:35',
        event: '',
        time_limit: 60,
      },
      summary: 'Save a new code routine: Close report.',
    })
  }

  it('ends when the bot asks the trader a question while it waits', () => {
    const waiting = codeRequest()

    const [ended] = withResolution([waiting], {
      request_id: waiting.request.request_id,
      decision: 'deny',
      source: 'asked',
    })

    expect(ended.outcome).toEqual({ status: 'resolved', decision: 'deny', source: 'asked' })
  })

  it('keeps its kind when it is read from the stream, and an unknown kind reads as an order', () => {
    expect(readEngineRequest({ kind: 'confirmation' }).kind).toBe('confirmation')
    expect(readEngineRequest({ kind: 'something new' }).kind).toBe('order')
  })

  it('shows the whole code, its kind, schedule and orders exactly as the API card does', async () => {
    const user = userEvent.setup()
    client.post.mockResolvedValue({ data: { status: 'success', decision: 'allow' } })
    renderCard(codeRequest())

    expect(screen.getByText('Save a new code routine: Close report')).toBeInTheDocument()
    expect(screen.getByText('The whole code, 1 line:')).toBeInTheDocument()
    expect(screen.getByText("print('the close')")).toBeInTheDocument()
    expect(screen.getByText('Code')).toBeInTheDocument()
    expect(screen.getByText('weekdays at 15:35')).toBeInTheDocument()
    expect(screen.getByText('60 seconds')).toBeInTheDocument()
    expect(screen.getByText(/It places no orders/)).toBeInTheDocument()
    expect(screen.queryByText('Save a new code routine: Close report.')).toBeNull()
    expect(screen.queryByText('routine_code')).toBeNull()
    expect(screen.queryByText(LIVE_WARNING)).toBeNull()

    await user.click(approve())

    expect(client.post).toHaveBeenCalledWith(ROUTE, { decision: 'allow' })
  })

  it('shows a resume with the routine as stored and the orders it places', () => {
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'routine_resume',
        args: {
          routine: 3,
          name: 'Desk',
          kind: 'code',
          when: 'Weekdays at 09:20 IST',
          orders: ORDERS_ON,
        },
        summary: 'Resume routine #3: Desk.',
      })
    )

    expect(screen.getByText('Resume routine #3: Desk')).toBeInTheDocument()
    expect(screen.getByText('Weekdays at 09:20 IST')).toBeInTheDocument()
    expect(screen.getByText(ORDERS_ON)).toBeInTheDocument()
    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
  })

  it('shows a delete with the routine as stored and its bot, under its own headline', () => {
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'routine_delete',
        args: {
          routine: 5,
          name: 'NHPC quote',
          bot: 'mossbot',
          kind: 'ai',
          when: 'Weekdays at 09:20 IST',
          task: 'Quote NHPC',
        },
        summary: 'Delete routine #5: NHPC quote.',
      })
    )

    expect(screen.getByText('Delete routine #5: NHPC quote')).toBeInTheDocument()
    expect(screen.queryByText('Delete routine #5: NHPC quote.')).toBeNull()
    expect(screen.getByText('mossbot')).toBeInTheDocument()
    expect(screen.getByText(/its run history goes with it/)).toBeInTheDocument()
    expect(screen.queryByText(LIVE_WARNING)).toBeNull()
  })
})

describe('the engine request card in Analyzer mode', () => {
  const WAITING = 'This turn is waiting for your approval.'

  function renderSave() {
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'save_python_strategy',
        args: { filename: 'ema', description: '', source: 'print(1)\n', hidden: [] },
        summary: 'Save the Python strategy ema.',
      })
    )
    return screen.getByText(WAITING)
  }

  afterEach(() => {
    document.documentElement.classList.remove('analyzer')
    theme.appMode = 'live'
  })

  it('takes its dark colours, since the Analyzer page is dark', () => {
    theme.appMode = 'analyzer'
    document.documentElement.classList.add('analyzer')
    const waiting = renderSave()
    const card = waiting.parentElement as HTMLElement

    expect(card.className).toContain('dark:bg-amber-950/40')
    expect(waiting.className).toContain('dark:text-amber-200')
    expect(card.matches(darkVariantSelector())).toBe(true)
    expect(waiting.matches(darkVariantSelector())).toBe(true)
  })

  it('keeps its light colours on a light page', () => {
    const waiting = renderSave()

    expect((waiting.parentElement as HTMLElement).matches(darkVariantSelector())).toBe(false)
  })
})

describe('the engine request card for a save', () => {
  it('shows the whole source under its own headline, as the API card does', () => {
    const source = `${'# a line of the strategy\n'.repeat(400)}print('the end')\n`
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'save_python_strategy',
        args: { filename: 'ema_cross', description: '', source, hidden: [] },
        summary: 'Save the Python strategy ema_cross.',
      })
    )

    expect(screen.getByText('Save the Python strategy ema_cross')).toBeInTheDocument()
    expect(screen.queryByText('Save the Python strategy ema_cross.')).toBeNull()
    expect(document.querySelector('pre')?.textContent).toBe(source)
    expect(approve()).toBeEnabled()
  })

  it('cannot be approved while part of it cannot be shown', () => {
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'save_flow',
        args: {
          name: 'Hook (imported)',
          workflow: '{}',
          hidden: ['The workflow writes out a password, key or token at nodes[0].data.headers.'],
        },
        missing: ['workflow'],
        summary: 'Save the flow: Hook (imported).',
      })
    )

    expect(screen.getByText(/writes out a password, key or token/)).toBeInTheDocument()
    expect(approve()).toBeDisabled()
  })
})

describe('the engine request card in a message', () => {
  it('sits where the turn paused, inside the answer that is still streaming', () => {
    const before = 'Placing it.'
    const message = createAgentMessage('assistant', `${before} Order 42 is open.`, {
      streaming: true,
      engineRequests: [{ ...engineRequest(), at: before.length }],
    })
    const { container } = withQuery(<Message message={message} />)
    const text = container.textContent ?? ''

    expect(text.indexOf(SUMMARY)).toBeGreaterThan(text.indexOf(before))
    expect(text.indexOf('Order 42 is open.')).toBeGreaterThan(text.indexOf(SUMMARY))
    expect(approve()).toBeEnabled()
  })

  it('shows a request alone in place of the thinking indicator', () => {
    const message = createAgentMessage('assistant', '', {
      streaming: true,
      engineRequests: [engineRequest()],
    })
    const { container } = withQuery(<Message message={message} />)

    expect(container.textContent).toContain(SUMMARY)
    expect(container.textContent).not.toContain('Thinking')
  })

  it('offers no answer on a reloaded message', () => {
    const message = createAgentMessage('assistant', 'Placing it.', {
      streaming: false,
      engineRequests: [engineRequest({}, { status: 'ended' })],
    })
    withQuery(<Message message={message} />)

    expect(screen.getByText('Expired.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
  })
})

describe('the approval level on an engine request', () => {
  it('shows the chat level on an order and says orders keep their own approval', () => {
    renderCard(engineRequest({ level: 'Full access' }))

    expect(
      screen.getByText('Approval level: Full access. Orders always keep their own approval.')
    ).toBeInTheDocument()
    expect(approve()).toBeEnabled()
  })

  it('shows the level on a save that waits at Ask for approval', () => {
    renderCard(
      engineRequest({
        kind: 'confirmation',
        tool: 'save_python_strategy',
        args: { filename: 'ema.py', source: 'print(1)', description: '' },
        level: 'Ask for approval',
      })
    )

    expect(screen.getByText('Approval level: Ask for approval')).toBeInTheDocument()
  })

  it('reads a save the level ran as run without asking, with no buttons', () => {
    const item = engineRequest({
      kind: 'confirmation',
      tool: 'save_python_strategy',
      args: { filename: 'ema.py', source: 'print(1)', description: '' },
      level: 'Full access',
    })
    const [resolved] = withResolution([item], {
      request_id: 'req-1',
      decision: 'allow',
      source: 'level',
    })

    renderCard(resolved)

    expect(
      screen.getByText('Ran without asking: this chat is at Full access. The result follows below.')
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
  })

  it('reads the level from the stream, and none when the server sent none', () => {
    expect(readEngineRequest({ level: 'Approve for me' }).level).toBe('Approve for me')
    expect(readEngineRequest({}).level).toBeNull()
  })
})

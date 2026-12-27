/**
 * The prefill end of the composer, the one thing it must never do, and the
 * files it can now carry.
 *
 * A Buy or Sell control on an instrument card writes a request into this box.
 * That is the entire mechanism, and it is a safety property rather than a
 * convenience: every order in this product pauses at a human approval gate, so
 * a control wired to an order tool would be the one path around it. The first
 * test here is that `onSend` is not called. If a future change makes a prefill
 * submit, it fails before anything reaches a broker.
 *
 * The second is smaller and still worth pinning: a prefill must not throw away
 * a half-written message. Losing what somebody was typing because they clicked
 * a button beside the answer is the kind of thing nobody reports and everybody
 * remembers.
 *
 * The attachment tests below pin the two halves of the vision gate, and the
 * second half is the one that matters: a model whose `supports_vision` column
 * is false but which LiteLLM knows can see must still accept a file, because
 * that is what the run will do. Reading the column alone would disable
 * attaching on every model configured on a real instance.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { type AgentModel, agentQueryKeys, type CatalogModel } from '@/api/agent'
import { prefillComposer, useComposerPrefill } from '@/lib/agent/composer'
import { act, fireEvent, render, renderHook, screen, userEvent } from '@/test/test-utils'
import { Composer } from './Composer'

const REQUEST = 'Buy 1 share of RELIANCE on NSE at market.'

/** What `GET /agent/api/models` answers with for this test. */
let models: AgentModel[] = []
/** Holds `GET /agent/api/models` unanswered while set. */
let modelsPending: Promise<AgentModel[]> | null = null
/** What `GET /agent/api/catalog/models` answers with for this test. */
let catalog: CatalogModel[] = []

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => modelsPending ?? models,
  listCatalogModels: async () => ({ available: true, provider: null, data: catalog }),
}))

/**
 * A configured model row.
 *
 * `supports_vision` defaults to false because that is what the column holds on
 * a real instance: it is an operator checkbox nobody ticks, and the resolution
 * that matters happens against LiteLLM's catalogue.
 */
function model(overrides: Partial<AgentModel> = {}): AgentModel {
  return {
    id: 1,
    provider_kind: 'openai',
    model_name: 'gpt-4o',
    display_name: 'GPT-4o',
    base_url: null,
    enabled: true,
    is_default: true,
    supports_reasoning: false,
    default_reasoning_effort: 'off',
    supports_vision: false,
    tools_unreliable: false,
    last_tested_at: null,
    last_test_ok: true,
    last_test_error: null,
    has_api_key: true,
    api_key_fingerprint: null,
    api_key_source: 'provider:openai',
    created_at: '',
    updated_at: '',
    ...overrides,
  }
}

/** One catalogue entry, which is LiteLLM's own opinion about that model. */
function entry(overrides: Partial<CatalogModel> = {}): CatalogModel {
  return {
    id: 'gpt-4o',
    provider: 'openai',
    qualified_id: 'openai/gpt-4o',
    catalog_key: 'gpt-4o',
    mode: 'chat',
    max_input_tokens: 128000,
    max_output_tokens: 16384,
    input_price_per_million: 2.5,
    output_price_per_million: 10,
    supports_function_calling: true,
    supports_vision: true,
    supports_reasoning: false,
    in_catalog: true,
    is_chat: true,
    ...overrides,
  }
}

function renderComposer(node: ReactElement, { modelsKnown = false } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (modelsKnown) client.setQueryData(agentQueryKeys.models(), models)
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function box(): HTMLTextAreaElement {
  return screen.getByLabelText('Message the agent') as HTMLTextAreaElement
}

function picker(): HTMLInputElement {
  return screen.getByLabelText('Choose files to attach') as HTMLInputElement
}

beforeEach(() => {
  models = [model()]
  modelsPending = null
  catalog = [entry()]
})

describe('Composer prefill', () => {
  it('fills the box and sends nothing', () => {
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={vi.fn()} running={false} />)

    act(() => {
      expect(prefillComposer(REQUEST)).toBe(true)
    })

    expect(box().value).toBe(REQUEST)
    expect(onSend).not.toHaveBeenCalled()
    // The send button is now live, because that is the operator's action and
    // theirs alone.
    expect(screen.getByRole('button', { name: 'Send the message' })).toBeEnabled()
  })

  it('keeps what the operator was already writing', async () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)
    await userEvent.type(box(), 'is this a good entry')

    act(() => {
      prefillComposer(REQUEST)
    })

    expect(box().value).toBe(`is this a good entry\n${REQUEST}`)
  })

  it('reports that nothing received it when no composer is mounted', () => {
    expect(prefillComposer(REQUEST)).toBe(false)
  })
})

/**
 * The chart panel mounts this same composer and is offered no order tools at
 * all, so a Buy on an answer's instrument card there would write a sentence the
 * surface can only refuse. "There is a box" is therefore not the question the
 * card is asking, and these pin the difference.
 */
describe('order controls follow the surface, not the box', () => {
  it('withholds them from a composer whose surface cannot order', () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} canOrder={false} />)
    expect(renderHook(() => useComposerPrefill()).result.current).toBe(false)
  })

  it('still takes a prefill there, because a chip is not an order', () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} canOrder={false} />)
    act(() => {
      expect(prefillComposer('Analyse the RELIANCE D chart.')).toBe(true)
    })
    expect(box().value).toBe('Analyse the RELIANCE D chart.')
  })

  it('offers them on a composer that can', () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)
    expect(renderHook(() => useComposerPrefill()).result.current).toBe(true)
  })
})

describe('attachments', () => {
  it('takes a picked file and lets it be taken off again', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.upload(picker(), new File(['abcde'], 'book.csv', { type: 'text/csv' }))

    expect(await screen.findByText('book.csv')).toBeInTheDocument()
    // The size, and the cap it is measured against, both shown from the first
    // file rather than only once it is nearly full.
    expect(screen.getByText('5 B')).toBeInTheDocument()
    expect(screen.getByText('5 B of 8.0 MB')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Remove book.csv' }))
    expect(screen.queryByText('book.csv')).not.toBeInTheDocument()
  })

  it('takes a pasted screenshot, which is how one actually arrives', async () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    fireEvent.paste(box(), {
      clipboardData: {
        files: [new File(['png bytes'], 'shot.png', { type: 'image/png' })],
        types: ['Files'],
      },
    })

    expect(await screen.findByText('shot.png')).toBeInTheDocument()
    // Pasting a file must not also drop its name into the message.
    expect(box().value).toBe('')
  })

  it('refuses a file over the per-file cap in the browser, and says which', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    const huge = new File(['x'], 'dump.png', { type: 'image/png' })
    Object.defineProperty(huge, 'size', { value: 4_000_001 })
    await user.upload(picker(), huge)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'dump.png is 4.0 MB, over the 4.0 MB limit for one file.'
    )
    expect(screen.queryByText('dump.png')).not.toBeInTheDocument()
  })

  it('sends the files with the message and then clears them', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={vi.fn()} running={false} />)

    await user.upload(picker(), new File(['abc'], 'note.txt', { type: 'text/plain' }))
    await screen.findByText('note.txt')
    await user.type(box(), 'what is in this file')
    await user.click(screen.getByRole('button', { name: 'Send the message' }))

    expect(onSend).toHaveBeenCalledTimes(1)
    const [text, turn] = onSend.mock.calls[0]
    expect(text).toBe('what is in this file')
    expect(turn.attachments).toHaveLength(1)
    expect(turn.attachments[0].name).toBe('note.txt')
    expect(turn.attachments[0].dataUrl.startsWith('data:')).toBe(true)
    expect(turn.webSearch).toBe(true)
    expect(screen.queryByText('note.txt')).not.toBeInTheDocument()
  })
})

/**
 * The vision gate.
 *
 * `supports_vision` on the row is an operator checkbox and the run does not
 * trust it: `providers.vision_capable` lets LiteLLM decide for any model it
 * carries metadata for. Both directions are pinned here because both have been
 * wrong in production for the other capability.
 */
describe('attaching follows what the model can actually read', () => {
  it('is offered when the catalogue says the model can see, whatever the column says', async () => {
    const user = userEvent.setup()
    models = [model({ supports_vision: false })]
    catalog = [entry({ supports_vision: true })]
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    const item = await screen.findByRole('menuitem', { name: 'Attach files' })
    expect(item).not.toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByText(/cannot read images/)).not.toBeInTheDocument()
  })

  it('refuses an image but takes a workbook when the model cannot see', async () => {
    const user = userEvent.setup()
    models = [
      model({ display_name: 'GPT-3.5 Turbo', model_name: 'gpt-3.5-turbo', supports_pdf: false }),
    ]
    catalog = [entry({ id: 'gpt-3.5-turbo', catalog_key: 'gpt-3.5-turbo', supports_vision: false })]
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    expect(
      await screen.findByText(
        'GPT-3.5 Turbo cannot read images. Pick a model that supports vision to attach one. ' +
          'Text, Word, Excel and zip files still attach.'
      )
    ).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Attach files' })).not.toHaveAttribute(
      'aria-disabled',
      'true'
    )
    await user.keyboard('{Escape}')

    const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0])
    fireEvent.paste(box(), {
      clipboardData: {
        files: [new File([png], 'shot.png', { type: 'image/png' })],
        types: ['Files'],
      },
    })
    expect(
      await screen.findByText(
        'GPT-3.5 Turbo cannot read images. Pick a model that supports vision to attach one.'
      )
    ).toBeInTheDocument()
    expect(screen.queryByText('shot.png')).not.toBeInTheDocument()

    const xlsx = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x14, 0, 0, 0])
    fireEvent.paste(box(), {
      clipboardData: { files: [new File([xlsx], 'trades.xlsx')], types: ['Files'] },
    })
    expect(await screen.findByText('trades.xlsx')).toBeInTheDocument()
  })

  it('takes a PDF on a model that reads one and refuses it by name on one that does not', async () => {
    const pdf = () =>
      new File([new TextEncoder().encode('%PDF-1.7\n%%EOF\n')], 'q3.pdf', {
        type: 'application/pdf',
      })
    models = [model({ supports_pdf: true })]
    catalog = [entry({ supports_vision: true })]
    const { unmount } = renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />
    )
    fireEvent.paste(box(), { clipboardData: { files: [pdf()], types: ['Files'] } })
    expect(await screen.findByText('q3.pdf')).toBeInTheDocument()
    unmount()

    models = [model({ display_name: 'DeepSeek Chat', supports_pdf: false })]
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />, {
      modelsKnown: true,
    })
    fireEvent.paste(box(), { clipboardData: { files: [pdf()], types: ['Files'] } })
    expect(
      await screen.findByText(
        'DeepSeek Chat cannot read PDF files. Pick a model that reads them to attach one.'
      )
    ).toBeInTheDocument()
    expect(screen.queryByText('q3.pdf')).not.toBeInTheDocument()
  })

  it('takes a PDF in a Claude Code chat and refuses it in a Codex one', async () => {
    const engineRow = (id: number, name: string, title: string) =>
      model({
        id,
        provider_kind: 'engine',
        model_name: name,
        display_name: title,
        is_default: false,
        has_api_key: false,
        api_key_source: null,
      })
    const pdf = new File([new TextEncoder().encode('%PDF-1.7\n')], 'q3.pdf', {
      type: 'application/pdf',
    })
    models = [
      model(),
      engineRow(2, 'claude_code/default', 'Claude Code'),
      engineRow(3, 'codex/default', 'Codex'),
    ]
    catalog = [entry({ supports_vision: true })]

    const { unmount } = renderComposer(
      <Composer modelId={2} onSend={vi.fn()} onStop={vi.fn()} running={false} />
    )
    fireEvent.paste(box(), { clipboardData: { files: [pdf], types: ['Files'] } })
    expect(await screen.findByText('q3.pdf')).toBeInTheDocument()
    unmount()

    renderComposer(<Composer modelId={3} onSend={vi.fn()} onStop={vi.fn()} running={false} />, {
      modelsKnown: true,
    })
    fireEvent.paste(box(), { clipboardData: { files: [pdf], types: ['Files'] } })
    expect(
      await screen.findByText(
        'Codex cannot read PDF files. Pick a model that reads them to attach one.'
      )
    ).toBeInTheDocument()
  })

  it('is offered while the model list has not answered, since unknown is not unable', async () => {
    const user = userEvent.setup()
    modelsPending = new Promise(() => {})
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} modelId={2} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))

    const item = await screen.findByRole('menuitem', { name: 'Attach files' })
    expect(item).not.toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByText(/cannot read images/)).not.toBeInTheDocument()
  })

  it('is offered on an engine row, pasted files included', async () => {
    const user = userEvent.setup()
    models = [
      model(),
      model({
        id: 2,
        provider_kind: 'engine',
        model_name: 'claude_code/default',
        display_name: 'Claude Code: its default model',
        is_default: false,
        has_api_key: false,
        api_key_source: null,
      }),
    ]
    catalog = [entry({ supports_vision: true })]
    renderComposer(<Composer modelId={2} onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    const item = await screen.findByRole('menuitem', { name: 'Attach files' })
    expect(item).not.toHaveAttribute('aria-disabled', 'true')
    await user.keyboard('{Escape}')

    fireEvent.paste(box(), {
      clipboardData: {
        files: [new File(['png bytes'], 'shot.png', { type: 'image/png' })],
        types: ['Files'],
      },
    })
    expect(await screen.findByText('shot.png')).toBeInTheDocument()
  })

  it('falls back to the operator checkbox for a model the catalogue never heard of', async () => {
    const user = userEvent.setup()
    models = [model({ model_name: 'llama-vision', supports_vision: true })]
    catalog = []
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    const item = await screen.findByRole('menuitem', { name: 'Attach files' })
    expect(item).not.toHaveAttribute('aria-disabled', 'true')
  })
})

describe('the "+" menu', () => {
  it('offers a chart screenshot only where there is a chart', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    expect(await screen.findByRole('menuitem', { name: 'Attach files' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Attach chart screenshot' })).toBeNull()
  })

  it('attaches the capture the surface hands back', async () => {
    const user = userEvent.setup()
    const capture = vi.fn().mockResolvedValue(
      new File(['png'], 'RELIANCE-D-2026-09-04-11-00.png', {
        type: 'image/png',
      })
    )
    renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} running={false} onCaptureChart={capture} />
    )

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Attach chart screenshot' }))

    expect(capture).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('RELIANCE-D-2026-09-04-11-00.png')).toBeInTheDocument()
  })

  it('carries the web search switch into the turn', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={vi.fn()} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Add to this message' }))
    await user.click(await screen.findByRole('menuitemcheckbox', { name: 'Web search' }))

    await user.type(box(), 'what happened to the nifty today')
    await user.click(screen.getByRole('button', { name: 'Send the message' }))

    expect(onSend.mock.calls[0][1].webSearch).toBe(false)
  })
})

describe('while a turn runs', () => {
  it("wears the working bot's colour on Stop, with a mark that reads on it", () => {
    renderComposer(
      <Composer
        onSend={vi.fn()}
        onStop={vi.fn()}
        onFollowUp={vi.fn()}
        steers
        running
        botColor="yellow"
      />
    )

    const stop = screen.getByRole('button', { name: 'Stop the running turn' })
    expect(stop).toHaveStyle({ backgroundColor: '#d8a729', color: '#111827' })
  })

  it("wears the bot's colour on Stop where the surface cannot send while it works", () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running botColor="#1e3a8a" />)

    const stop = screen.getByRole('button', { name: 'Stop the running turn' })
    expect(stop).toHaveStyle({ backgroundColor: '#1e3a8a', color: '#ffffff' })
  })

  it('steers the message into the turn on Enter by default, and clears the box', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer onSend={onSend} onStop={vi.fn()} onFollowUp={onFollowUp} steers running />
    )

    await user.type(box(), 'and BANKNIFTY?{Enter}')

    expect(onFollowUp).toHaveBeenCalledWith(
      'and BANKNIFTY?',
      { attachments: [], webSearch: true },
      'steer'
    )
    expect(onSend).not.toHaveBeenCalled()
    expect(box().value).toBe('')
  })

  it('does the other with Ctrl or Cmd and Enter', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} onFollowUp={onFollowUp} steers running />
    )

    await user.type(box(), 'later{Control>}{Enter}{/Control}')
    await user.type(box(), 'and later{Meta>}{Enter}{/Meta}')

    expect(onFollowUp.mock.calls.map((call) => call[2])).toEqual(['queue', 'queue'])
  })

  it("queues on Enter when that is the trader's default, and Ctrl and Enter steers", async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer
        onSend={vi.fn()}
        onStop={vi.fn()}
        onFollowUp={onFollowUp}
        steers
        followUpDefault="queue"
        running
      />
    )

    await user.type(box(), 'first{Enter}')
    await user.type(box(), 'second{Control>}{Enter}{/Control}')

    expect(onFollowUp.mock.calls.map((call) => call[2])).toEqual(['queue', 'steer'])
  })

  it('queues when the turn waits on the trader, whatever the key', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} onFollowUp={onFollowUp} steers={false} running />
    )

    await user.type(box(), 'first{Enter}')
    await user.type(box(), 'second{Control>}{Enter}{/Control}')

    expect(onFollowUp.mock.calls.map((call) => call[2])).toEqual(['queue', 'queue'])
  })

  it('names the bot and what Enter does in the empty box', () => {
    renderComposer(
      <Composer
        onSend={vi.fn()}
        onStop={vi.fn()}
        onFollowUp={vi.fn()}
        steers
        botName="Options desk"
        running
      />
    )

    expect(box()).toHaveAttribute(
      'placeholder',
      'Options desk is working. Enter sends this into the running turn'
    )
  })

  it('offers Steer now, Queue and Stop and send beside Send', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer
        onSend={vi.fn()}
        onStop={vi.fn()}
        onFollowUp={onFollowUp}
        steers
        botName="Options desk"
        running
      />
    )
    await user.type(box(), 'start over with BANKNIFTY')

    await user.click(screen.getByRole('button', { name: 'Ways to send while the bot works' }))
    const items = screen.getAllByRole('menuitem').map((item) => item.textContent ?? '')
    expect(items).toHaveLength(3)
    expect(items[0]).toContain('Steer now')
    expect(items[1]).toContain('Queue')
    expect(items[2]).toContain('Stop and send')
    await user.click(screen.getAllByRole('menuitem')[2])

    expect(onFollowUp).toHaveBeenCalledWith(
      'start over with BANKNIFTY',
      { attachments: [], webSearch: true },
      'restart'
    )
    expect(screen.getByRole('button', { name: 'Stop the running turn' })).toBeInTheDocument()
  })

  it('sends files with the message too, for the server to steer or hold', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} onFollowUp={onFollowUp} steers running />
    )

    await user.upload(picker(), new File(['abc'], 'note.txt', { type: 'text/plain' }))
    await screen.findByText('note.txt')
    await user.type(box(), 'what is in this file{Enter}')

    expect(onFollowUp).toHaveBeenCalledTimes(1)
    const [, turn, choice] = onFollowUp.mock.calls[0]
    expect(turn.attachments.map((file: { name: string }) => file.name)).toEqual(['note.txt'])
    expect(choice).toBe('steer')
  })

  it('sends nothing on a surface that cannot take a message mid-turn', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={vi.fn()} running />)

    await user.type(box(), 'and BANKNIFTY?{Enter}')

    expect(onSend).not.toHaveBeenCalled()
    expect(box().value).toBe('and BANKNIFTY?')
  })
})

describe('commands', () => {
  it('runs a bare /compact instead of sending it, and clears the box', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    const onCommand = vi.fn(() => null)
    renderComposer(
      <Composer onSend={onSend} onStop={vi.fn()} onCommand={onCommand} running={false} />
    )

    await user.type(box(), '/compact{Enter}')

    expect(onCommand).toHaveBeenCalledWith('compact')
    expect(onSend).not.toHaveBeenCalled()
    expect(box().value).toBe('')
  })

  it('keeps the text and says why when the command cannot run, until the box changes', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    const onCommand = vi.fn(() => 'Stop the answer first, then compact the chat.')
    renderComposer(
      <Composer
        onSend={vi.fn()}
        onStop={vi.fn()}
        onFollowUp={onFollowUp}
        onCommand={onCommand}
        running
      />
    )

    await user.type(box(), '/compact{Enter}')

    expect(onFollowUp).not.toHaveBeenCalled()
    expect(box().value).toBe('/compact')
    expect(screen.getByText('Stop the answer first, then compact the chat.')).toBeInTheDocument()

    await user.type(box(), ' now')
    expect(screen.queryByText('Stop the answer first, then compact the chat.')).toBeNull()
  })

  it('sends a command with words after it as typed', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    const onCommand = vi.fn(() => null)
    renderComposer(
      <Composer onSend={onSend} onStop={vi.fn()} onCommand={onCommand} running={false} />
    )

    await user.type(box(), '/compact keep the order ids{Enter}')

    expect(onCommand).not.toHaveBeenCalled()
    expect(onSend.mock.calls[0][0]).toBe('/compact keep the order ids')
  })

  it('sends /context as typed where nothing runs commands', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={vi.fn()} running={false} />)

    await user.type(box(), '/context{Enter}')

    expect(onSend.mock.calls[0][0]).toBe('/context')
  })
})

describe('shortcuts', () => {
  it('hands Ctrl+Shift+K in the box to the chat, and types nothing', async () => {
    const user = userEvent.setup()
    const onShortcut = vi.fn((event: { key: string; ctrlKey: boolean; shiftKey: boolean }) =>
      Boolean(event.ctrlKey && event.shiftKey && event.key.toLowerCase() === 'k')
    )
    renderComposer(
      <Composer onSend={vi.fn()} onStop={vi.fn()} running={false} onShortcut={onShortcut} />
    )
    const box = screen.getByLabelText('Message the agent')

    await user.type(box, 'hi{Control>}{Shift>}K{/Shift}{/Control}')

    expect(onShortcut).toHaveBeenCalled()
    expect(onShortcut.mock.results.some((result) => result.value === true)).toBe(true)
    expect(box).toHaveValue('hi')
  })
})

describe('pasting words', () => {
  function clipboard(text: string) {
    return { clipboardData: { files: [], items: [], types: ['text/plain'], getData: () => text } }
  }

  it('drops the blank lines a copied paragraph brings, where the caret is', () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)
    box().value = 'Hi: '
    box().setSelectionRange(4, 4)

    const browserPasted = fireEvent.paste(box(), clipboard('Show me the NIFTY chain\r\n\r\n'))

    expect(browserPasted).toBe(false)
    expect(box().value).toBe('Hi: Show me the NIFTY chain')
    expect(screen.getByRole('button', { name: /send/i })).toBeEnabled()
  })

  it('leaves words with nothing to trim to the browser', () => {
    renderComposer(<Composer onSend={vi.fn()} onStop={vi.fn()} running={false} />)

    expect(fireEvent.paste(box(), clipboard('plain words\r\nsecond line'))).toBe(true)
  })
})

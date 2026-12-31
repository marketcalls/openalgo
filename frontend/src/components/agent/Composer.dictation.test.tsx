import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SpeechRecognitionLike, SpeechResultsLike } from '@/lib/agent/useDictation'
import { MIC_REFUSED, NO_DICTATION } from '@/lib/agent/useDictation'
import { act, render, screen, userEvent } from '@/test/test-utils'
import { Composer } from './Composer'

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  listModels: async () => [],
  listCatalogModels: async () => ({ available: true, provider: null, data: [] }),
}))

/** The browser's recognizer, driven by the test. */
class FakeRecognition implements SpeechRecognitionLike {
  static last: FakeRecognition | null = null
  continuous = false
  interimResults = false
  lang = ''
  onresult: ((event: SpeechResultsLike) => void) | null = null
  onerror: ((event: { error: string }) => void) | null = null
  onend: (() => void) | null = null
  started = false
  aborted = false

  constructor() {
    FakeRecognition.last = this
  }

  start() {
    this.started = true
  }

  stop() {
    this.onend?.()
  }

  abort() {
    this.aborted = true
    this.onend?.()
  }

  hear(...said: Array<[string, boolean]>) {
    act(() =>
      this.onresult?.({
        resultIndex: 0,
        results: said.map(([transcript, isFinal]) => ({ isFinal, 0: { transcript } })),
      })
    )
  }
}

function renderComposer(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

function box(): HTMLTextAreaElement {
  return screen.getByLabelText('Message the agent') as HTMLTextAreaElement
}

describe('dictation', () => {
  beforeEach(() => {
    FakeRecognition.last = null
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
  })

  afterEach(() => vi.unstubAllGlobals())

  it('writes what it hears after what the box held, and never sends', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={() => {}} running={false} />)
    await user.type(box(), 'Check NIFTY')

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    const recognition = FakeRecognition.last as FakeRecognition
    expect(recognition.started && recognition.continuous && recognition.interimResults).toBe(true)
    recognition.hear(['and BANKNIFTY', false])
    expect(box()).toHaveValue('Check NIFTY and BANKNIFTY')
    recognition.hear(['and BANKNIFTY levels', true])
    expect(box()).toHaveValue('Check NIFTY and BANKNIFTY levels')

    await user.click(screen.getByRole('button', { name: 'Stop dictating' }))
    expect(onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send the message' })).toBeEnabled()
  })

  it('stops when the trader types into the box, keeping what was typed', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={() => {}} onStop={() => {}} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    const recognition = FakeRecognition.last as FakeRecognition
    recognition.hear(['buy one lot', false])
    await user.type(box(), ' now')
    recognition.hear(['buy one lot of NIFTY', true])

    expect(recognition.aborted).toBe(true)
    expect(box()).toHaveValue('buy one lot now')
    expect(screen.getByRole('button', { name: 'Dictate into the message' })).toBeInTheDocument()
  })

  it('stops on the first key pressed in the box, before the browser hears anything more', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={() => {}} onStop={() => {}} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    const recognition = FakeRecognition.last as FakeRecognition
    recognition.hear(['buy one lot', false])
    await user.type(box(), '{Shift}')
    expect(recognition.aborted).toBe(false)
    await user.type(box(), '{Backspace}')

    expect(recognition.aborted).toBe(true)
    recognition.hear(['buy one lot of BANKNIFTY', true])
    expect(box()).toHaveValue('buy one lo')
    expect(screen.getByRole('button', { name: 'Dictate into the message' })).toBeInTheDocument()
  })

  it('never writes into a box the message was already sent from', async () => {
    const user = userEvent.setup()
    const onSend = vi.fn()
    renderComposer(<Composer onSend={onSend} onStop={() => {}} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    const recognition = FakeRecognition.last as FakeRecognition
    recognition.hear(['sell NIFTY', true])
    await user.click(screen.getByRole('button', { name: 'Send the message' }))

    expect(onSend).toHaveBeenCalledOnce()
    expect(recognition.aborted).toBe(true)
    recognition.hear(['sell NIFTY at market', true])
    expect(box()).toHaveValue('')
  })

  it('takes dictation while the bot works, into a message that waits for Enter', async () => {
    const user = userEvent.setup()
    const onFollowUp = vi.fn()
    renderComposer(
      <Composer
        onSend={() => {}}
        onStop={() => {}}
        onFollowUp={onFollowUp}
        steers
        running
        botName="Ava"
      />
    )

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    ;(FakeRecognition.last as FakeRecognition).hear(['use the weekly expiry', true])

    expect(box()).toHaveValue('use the weekly expiry')
    expect(onFollowUp).not.toHaveBeenCalled()
    await user.type(box(), '{Enter}')
    expect(onFollowUp).toHaveBeenCalledWith(
      'use the weekly expiry',
      expect.anything(),
      expect.any(String)
    )
  })

  it('says when the browser was not allowed the microphone', async () => {
    const user = userEvent.setup()
    renderComposer(<Composer onSend={() => {}} onStop={() => {}} running={false} />)

    await user.click(screen.getByRole('button', { name: 'Dictate into the message' }))
    act(() => (FakeRecognition.last as FakeRecognition).onerror?.({ error: 'not-allowed' }))

    expect(screen.getByRole('alert')).toHaveTextContent(MIC_REFUSED)
  })
})

describe('dictation in a browser without speech recognition', () => {
  it('cannot be started, and says so', () => {
    renderComposer(<Composer onSend={() => {}} onStop={() => {}} running={false} />)

    const mic = screen.getByRole('button', { name: 'Dictate into the message' })
    expect(mic).toBeDisabled()
    expect(mic).toHaveAttribute('title', NO_DICTATION)
  })
})

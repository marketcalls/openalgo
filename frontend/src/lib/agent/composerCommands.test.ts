import { describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@/test/test-utils'
import type { ContextReading } from './context'
import {
  composerCommand,
  NO_READING_YET,
  NOTHING_TO_COMPACT,
  STOP_BEFORE_COMPACT,
  useComposerCommands,
} from './composerCommands'

const READING: ContextReading = { tokens: 30_000, window: 200_000, percent: 15 }

describe('composerCommand', () => {
  it('reads the bare words, in any case and with spaces around them', () => {
    expect(composerCommand('/compact')).toBe('compact')
    expect(composerCommand('  /CONTEXT  ')).toBe('context')
  })

  it('leaves anything else to the model', () => {
    expect(composerCommand('/compact keep the order ids')).toBeNull()
    expect(composerCommand('/clear')).toBeNull()
    expect(composerCommand('compact')).toBeNull()
    expect(composerCommand('what does /context mean?')).toBeNull()
  })
})

function commands(
  props: Partial<Parameters<typeof useComposerCommands>[0]> = {},
  onCompact = vi.fn()
) {
  return renderHook((overrides: Partial<Parameters<typeof useComposerCommands>[0]>) =>
    useComposerCommands({
      conversationId: 7,
      running: false,
      reading: READING,
      onCompact,
      ...props,
      ...overrides,
    })
  )
}

describe('useComposerCommands', () => {
  it('compacts the chat on /compact', () => {
    const onCompact = vi.fn()
    const { result } = commands({}, onCompact)

    expect(result.current.handleCommand('compact')).toBeNull()
    expect(onCompact).toHaveBeenCalledTimes(1)
  })

  it('says why /compact cannot run while an answer runs or before the chat has one', () => {
    const onCompact = vi.fn()
    expect(commands({ running: true }, onCompact).result.current.handleCommand('compact')).toBe(
      STOP_BEFORE_COMPACT
    )
    expect(
      commands({ conversationId: null }, onCompact).result.current.handleCommand('compact')
    ).toBe(NOTHING_TO_COMPACT)
    expect(onCompact).not.toHaveBeenCalled()
  })

  it('shows the reading on /context, in this chat only', () => {
    const { result, rerender } = commands()
    expect(result.current.contextAsked).toBe(false)

    act(() => {
      expect(result.current.handleCommand('context')).toBeNull()
    })
    expect(result.current.contextAsked).toBe(true)

    rerender({ conversationId: 8 })
    expect(result.current.contextAsked).toBe(false)
  })

  it('says there is no reading yet when no answer measured one', () => {
    const { result } = commands({ reading: null })

    act(() => {
      expect(result.current.handleCommand('context')).toBe(NO_READING_YET)
    })
    expect(result.current.contextAsked).toBe(false)
  })
})

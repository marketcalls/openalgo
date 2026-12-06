import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { type AgentMessage, createAgentMessage } from './useAgentStream'
import { FOUND_FLASH_MS, useFocusMessage } from './useThreadScroll'

function thread(...ids: string[]): HTMLElement {
  const element = document.createElement('div')
  for (const id of ids) {
    const message = document.createElement('div')
    message.dataset.messageId = id
    element.append(message)
  }
  return element
}

const SHOWN: AgentMessage[] = [createAgentMessage('user', 'NIFTY?', { id: 'stored-5' })]

afterEach(() => {
  vi.useRealTimers()
})

describe('useFocusMessage', () => {
  it('outlines the message found for a while and says it was found', () => {
    vi.useFakeTimers()
    const element = thread('stored-4', 'stored-5')
    const onFound = vi.fn()

    renderHook(() => useFocusMessage({ current: element }, SHOWN, 5, onFound))

    const found = element.querySelector('[data-message-id="stored-5"]')
    expect(onFound).toHaveBeenCalledTimes(1)
    expect(found?.classList.contains('ring-2')).toBe(true)
    vi.advanceTimersByTime(FOUND_FLASH_MS)
    expect(found?.classList.contains('ring-2')).toBe(false)
  })

  it('waits while the message is not on screen yet', () => {
    const onFound = vi.fn()

    renderHook(() => useFocusMessage({ current: thread('stored-4') }, SHOWN, 5, onFound))

    expect(onFound).not.toHaveBeenCalled()
  })
})

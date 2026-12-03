import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatGptStatus } from '@/api/agent'
import { render, screen, userEvent } from '@/test/test-utils'
import { ChatGptSignInAgainBanner, SIGN_IN_AGAIN_DISMISSED_KEY } from './ChatGptSignInAgainBanner'

let statusAnswer: ChatGptStatus
let statusFails = false
const statusCalls = vi.fn()

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getChatGptStatus: async () => {
    statusCalls()
    if (statusFails) throw new Error('Request failed with status code 404')
    return statusAnswer
  },
}))

function status(overrides: Partial<ChatGptStatus> = {}): ChatGptStatus {
  return {
    authorised: false,
    email: null,
    fingerprint: '',
    plan_usage_allowed: false,
    transferred: false,
    account_saved: false,
    direct_sign_in: false,
    old_sign_in_removed: true,
    login: { state: 'idle', flow_id: null, expires_at: null, message: '' },
    ...overrides,
  }
}

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
}

const BANNER = { name: 'Sign in to ChatGPT again' }

class MemoryStorage {
  #items = new Map<string, string>()
  get length() {
    return this.#items.size
  }
  key(index: number) {
    return [...this.#items.keys()][index] ?? null
  }
  getItem(key: string) {
    return this.#items.get(key) ?? null
  }
  setItem(key: string, value: string) {
    this.#items.set(key, String(value))
  }
  removeItem(key: string) {
    this.#items.delete(key)
  }
  clear() {
    this.#items.clear()
  }
}

// Node 25 and later put an unusable `localStorage` global over jsdom's unless
// started with --localstorage-file or --no-experimental-webstorage.
beforeAll(() => {
  if (typeof window.localStorage?.setItem !== 'function') {
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      value: new MemoryStorage(),
    })
  }
})

beforeEach(() => {
  window.localStorage.clear()
  statusAnswer = status()
  statusFails = false
  statusCalls.mockReset()
})

describe('ChatGptSignInAgainBanner', () => {
  it('asks a trader whose earlier sign-in was removed to sign in again', async () => {
    wrap(<ChatGptSignInAgainBanner />)

    const banner = await screen.findByRole('region', BANNER)
    expect(banner).toHaveTextContent('your earlier sign-in was removed')
    expect(screen.getByRole('link', { name: 'Sign in again' })).toHaveAttribute(
      'href',
      '/agent/config'
    )
  })

  it('goes away when dismissed and stays away on the next visit', async () => {
    const user = userEvent.setup()
    const first = wrap(<ChatGptSignInAgainBanner />)

    await user.click(await screen.findByRole('button', { name: 'Dismiss' }))

    expect(screen.queryByRole('region', BANNER)).not.toBeInTheDocument()
    expect(window.localStorage.getItem(SIGN_IN_AGAIN_DISMISSED_KEY)).toBe('1')
    first.unmount()
    statusCalls.mockReset()

    wrap(<ChatGptSignInAgainBanner />)

    expect(screen.queryByRole('region', BANNER)).not.toBeInTheDocument()
    expect(statusCalls).not.toHaveBeenCalled()
  })

  it.each([
    ['the old sign-in was not removed', status({ old_sign_in_removed: false })],
    ['the trader has signed in again', status({ authorised: true })],
  ])('shows nothing when %s', async (_name, answer) => {
    statusAnswer = answer
    const { container } = wrap(<ChatGptSignInAgainBanner />)

    await vi.waitFor(() => expect(statusCalls).toHaveBeenCalled())
    await Promise.resolve()
    expect(container.textContent).toBe('')
  })

  it('shows nothing when the status cannot be read', async () => {
    statusFails = true
    const { container } = wrap(<ChatGptSignInAgainBanner />)

    await vi.waitFor(() => expect(statusCalls).toHaveBeenCalled())
    expect(container.textContent).toBe('')
  })

  it('stores nothing but its own dismissal and logs nothing', async () => {
    const setItem = vi.spyOn(Object.getPrototypeOf(window.localStorage), 'setItem')
    const user = userEvent.setup()
    wrap(<ChatGptSignInAgainBanner />)

    await user.click(await screen.findByRole('button', { name: 'Dismiss' }))

    expect(setItem.mock.calls).toEqual([[SIGN_IN_AGAIN_DISMISSED_KEY, '1']])
    setItem.mockRestore()
    const source = readFileSync(
      join(process.cwd(), 'src', 'components', 'agent', 'ChatGptSignInAgainBanner.tsx'),
      'utf8'
    )
    expect(source).not.toMatch(/\bconsole\./)
  })
})

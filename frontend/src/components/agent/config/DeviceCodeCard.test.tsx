import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { signInFlow } from '@/test/engineFixtures'
import { render, screen, userEvent } from '@/test/test-utils'
import { DeviceCodeCard } from './DeviceCodeCard'
import { allowedSignInLink, secondsLeft } from './deviceSignIn'

const CODEX_HOSTS = ['auth.openai.com']
const GROK_HOSTS = ['x.ai', 'grok.com']

describe('allowedSignInLink', () => {
  it.each([
    ['https://auth.openai.com/codex/device', CODEX_HOSTS, true],
    ['https://accounts.x.ai/device?user_code=ABCD-1234', GROK_HOSTS, true],
    ['https://grok.com/device', GROK_HOSTS, true],
    ['http://auth.openai.com/codex/device', CODEX_HOSTS, false],
    ['https://auth.openai.com.evil.example/codex/device', CODEX_HOSTS, false],
    ['https://evilauth.openai.com.example/', CODEX_HOSTS, false],
    ['https://notx.ai/device', GROK_HOSTS, false],
    ['https://user:pass@auth.openai.com/codex/device', CODEX_HOSTS, false],
    ['https://auth.openai.com:8443/codex/device', CODEX_HOSTS, false],
    ['https://auth.openai.com/codex/device#code', CODEX_HOSTS, false],
    ['javascript:alert(1)', CODEX_HOSTS, false],
    ['not a url', CODEX_HOSTS, false],
    ['https://auth.openai.com/codex/device', [], false],
    ['https://auth.openai.com/codex/device', [''], false],
  ])('%s against %j is allowed: %s', (value, hosts, allowed) => {
    expect(allowedSignInLink(value, hosts) !== null).toBe(allowed)
  })

  it('shows nothing for a missing link', () => {
    expect(allowedSignInLink(null, CODEX_HOSTS)).toBeNull()
    expect(allowedSignInLink('', CODEX_HOSTS)).toBeNull()
  })
})

describe('secondsLeft', () => {
  it('counts down in whole seconds and never below zero', () => {
    expect(secondsLeft(1_800_000_900, 1_800_000_000_000)).toBe(900)
    expect(secondsLeft(1_800_000_900, 1_800_000_899_400)).toBe(1)
    expect(secondsLeft(1_800_000_900, 1_800_001_000_000)).toBe(0)
  })

  it('is unknown rather than zero without a deadline', () => {
    expect(secondsLeft(null, Date.now())).toBeNull()
    expect(secondsLeft(Number.NaN, Date.now())).toBeNull()
  })
})

describe('DeviceCodeCard', () => {
  const consoleSpies: Array<ReturnType<typeof vi.spyOn>> = []

  beforeEach(() => {
    for (const method of ['log', 'info', 'debug', 'warn', 'error'] as const) {
      consoleSpies.push(vi.spyOn(console, method))
    }
  })

  afterEach(() => {
    for (const spy of consoleSpies.splice(0)) spy.mockRestore()
  })

  function renderCard(overrides = {}, onCancel = vi.fn(), cancelling = false) {
    render(
      <DeviceCodeCard
        title="Codex"
        flow={signInFlow(overrides)}
        linkHosts={CODEX_HOSTS}
        onCancel={onCancel}
        cancelling={cancelling}
      />
    )
    return onCancel
  }

  it('shows the vendor link in a new tab without an opener, the code and the deadline', () => {
    renderCard()

    const link = screen.getByRole('link', { name: 'auth.openai.com/codex/device' })
    expect(link).toHaveAttribute('href', 'https://auth.openai.com/codex/device')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByText('ABCD-EFGH')).toBeInTheDocument()
    expect(screen.getByText(/Expires in 1[45]:/)).toBeInTheDocument()
    expect(screen.getByText(/If anything else asks you for it, cancel/)).toBeInTheDocument()
  })

  it('copies the code', async () => {
    const user = userEvent.setup()
    renderCard()

    await user.click(screen.getByRole('button', { name: 'Copy code' }))

    expect(await navigator.clipboard.readText()).toBe('ABCD-EFGH')
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('cancels', async () => {
    const onCancel = renderCard()

    await userEvent.click(screen.getByRole('button', { name: 'Cancel sign-in' }))

    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('shows no countdown when the CLI names no deadline', () => {
    renderCard({ expires_at: null })

    expect(screen.getByText('ABCD-EFGH')).toBeInTheDocument()
    expect(screen.queryByText(/Expires in/)).not.toBeInTheDocument()
  })

  it('says so once the code has run out while still waiting', () => {
    renderCard({ expires_at: Date.now() / 1000 - 5 })

    expect(screen.getByText(/This code has expired/)).toBeInTheDocument()
  })

  it.each([
    'https://auth.openai.com.evil.example/codex/device',
    'http://auth.openai.com/codex/device',
  ])('shows neither the link nor the code for %s', (url) => {
    const { container } = render(
      <DeviceCodeCard
        title="Codex"
        flow={signInFlow({ verification_url: url })}
        linkHosts={CODEX_HOSTS}
        onCancel={vi.fn()}
        cancelling={false}
      />
    )

    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(container.textContent).not.toContain('ABCD-EFGH')
    expect(container.textContent).not.toContain('evil')
    expect(screen.getByText(/not on its vendor's own site/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('waits for the CLI to print its link', () => {
    renderCard({ state: 'starting', verification_url: null, user_code: null, expires_at: null })

    expect(screen.getByText(/Waiting for Codex to show its sign-in link/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('tells a browser sign-in to finish in the window the CLI opened, with no link, code or countdown', () => {
    render(
      <DeviceCodeCard
        title="Antigravity"
        flow={signInFlow({
          kind: 'antigravity',
          verification_url: null,
          user_code: null,
          expires_at: Date.now() / 1000 + 300,
        })}
        linkHosts={[]}
        inBrowser
        onCancel={vi.fn()}
        cancelling={false}
      />
    )

    expect(
      screen.getByText(/Finish signing in in the browser window Antigravity opened/)
    ).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByText(/Expires in/)).toBeNull()
    expect(screen.queryByText(/Waiting for Antigravity/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('offers the link alone when the vendor prints no code', () => {
    renderCard({ user_code: null })

    expect(screen.getByRole('link')).toBeInTheDocument()
    expect(screen.getByText('Finish signing in on that page.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy code' })).not.toBeInTheDocument()
  })

  it.each([
    ['signed_in', '', 'Codex is signed in.'],
    [
      'signed_in',
      'Codex is already signed in with an API key. Choose Sign in again to replace it with a ChatGPT sign-in.',
      'Codex is already signed in with an API key. Choose Sign in again',
    ],
    ['cancelled', '', 'Sign-in cancelled.'],
    [
      'cancelled',
      'Sign-in cancelled. Codex stopped on the machine running OpenAlgo.',
      'Codex stopped',
    ],
    ['expired', '', 'The code was not entered in time, so it stopped working.'],
    ['failed', 'Update Codex on the machine running OpenAlgo.', 'Update Codex on the machine'],
    ['failed', '', 'Codex could not be signed in.'],
  ] as const)('reports the final state %s', (state, message, expected) => {
    renderCard({ state, message, user_code: null, verification_url: null })

    expect(screen.getByRole('status')).toHaveTextContent(expected)
    expect(screen.queryByRole('button', { name: 'Cancel sign-in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('renders nothing for a flow that never ran', () => {
    const { container } = render(
      <DeviceCodeCard
        title="Codex"
        flow={signInFlow({ state: 'idle', flow_id: null })}
        linkHosts={CODEX_HOSTS}
        onCancel={vi.fn()}
        cancelling={false}
      />
    )

    expect(container.textContent).toBe('')
  })

  it('never stores or logs the code', async () => {
    const storages = [globalThis.localStorage, globalThis.sessionStorage].filter(
      (storage): storage is Storage => typeof storage?.setItem === 'function'
    )
    const setItems = storages.map((storage) => vi.spyOn(storage, 'setItem'))
    const user = userEvent.setup()
    renderCard()

    await user.click(screen.getByRole('button', { name: 'Copy code' }))

    for (const setItem of setItems) expect(setItem).not.toHaveBeenCalled()
    for (const storage of storages) {
      expect(JSON.stringify({ ...storage })).not.toContain('ABCD-EFGH')
    }
    for (const spy of consoleSpies) expect(spy).not.toHaveBeenCalled()
    for (const setItem of setItems) setItem.mockRestore()
  })

  it.each([
    'components/agent/config/DeviceCodeCard.tsx',
    'components/agent/config/EngineDeviceSignIn.tsx',
    'components/agent/config/CopyButton.tsx',
    'api/agentEngines.ts',
  ])('%s never touches browser storage or the console', (file) => {
    const source = readFileSync(join(process.cwd(), 'src', file), 'utf8')
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})

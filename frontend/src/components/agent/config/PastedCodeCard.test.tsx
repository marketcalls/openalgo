import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { signInFlow } from '@/test/engineFixtures'
import { render, screen, userEvent } from '@/test/test-utils'
import { PastedCodeCard } from './PastedCodeCard'

const HOSTS = ['accounts.google.com']
const LINK =
  'https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code&state=s1'
const CODE = '4/fake-secret-code'

describe('PastedCodeCard', () => {
  const consoleSpies: Array<ReturnType<typeof vi.spyOn>> = []

  beforeEach(() => {
    for (const method of ['log', 'info', 'debug', 'warn', 'error'] as const) {
      consoleSpies.push(vi.spyOn(console, method))
    }
  })

  afterEach(() => {
    for (const spy of consoleSpies.splice(0)) spy.mockRestore()
  })

  function renderCard(
    overrides = {},
    props: Partial<Parameters<typeof PastedCodeCard>[0]> = {}
  ): { onSend: ReturnType<typeof vi.fn>; onCancel: ReturnType<typeof vi.fn> } {
    const onSend = vi.fn()
    const onCancel = vi.fn()
    render(
      <PastedCodeCard
        title="Antigravity"
        account="Google"
        flow={signInFlow({
          kind: 'antigravity',
          verification_url: LINK,
          user_code: null,
          expires_at: Date.now() / 1000 + 600,
          ...overrides,
        })}
        linkHosts={HOSTS}
        sending={false}
        sendError={null}
        onSend={onSend}
        onCancel={onCancel}
        cancelling={false}
        {...props}
      />
    )
    return { onSend, onCancel }
  }

  it("opens Google's page in a new tab without an opener, and says when the sign-in expires", () => {
    renderCard()

    const open = screen.getByRole('link', { name: 'Open Google sign-in' })
    expect(open).toHaveAttribute('href', LINK)
    expect(open).toHaveAttribute('target', '_blank')
    expect(open).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByText('It opens accounts.google.com in a new tab.')).toBeInTheDocument()
    expect(screen.getByText(/^Sign-in expires at \d{1,2}:\d{2}/)).toBeInTheDocument()
  })

  it('sends the pasted code trimmed, once, and clears the field', async () => {
    const user = userEvent.setup()
    const { onSend } = renderCard()
    const field = screen.getByRole('textbox', { name: 'Sign-in code or page address' })

    expect(screen.getByRole('button', { name: 'Send code' })).toBeDisabled()
    await user.type(field, `  ${CODE}  `)
    await user.click(screen.getByRole('button', { name: 'Send code' }))

    expect(onSend).toHaveBeenCalledExactlyOnceWith(CODE)
    expect(field).toHaveValue('')
  })

  it('shows the server sentence for a refused code', () => {
    renderCard({}, { sendError: 'That does not look like a sign-in code.' })

    expect(screen.getByRole('alert')).toHaveTextContent('That does not look like a sign-in code.')
  })

  it.each([
    'https://accounts.google.com.evil.example/o/oauth2/v2/auth',
    'http://accounts.google.com/o/oauth2/v2/auth',
  ])('shows neither a link nor the field for %s', (url) => {
    renderCard({ verification_url: url })

    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByText(/not on Google's own site/)).toBeInTheDocument()
    expect(document.body.textContent).not.toContain('evil')
  })

  it('waits for the link while the CLI starts', () => {
    renderCard({ state: 'starting', verification_url: null, expires_at: null })

    expect(screen.getByText(/The Google link appears here when it is ready/)).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('checks the code with no link or field once it is sent', () => {
    renderCard({ state: 'verifying', verification_url: null })

    expect(screen.getByText(/Checking the code with Google/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('cancels', async () => {
    const { onCancel } = renderCard()

    await userEvent.click(screen.getByRole('button', { name: 'Cancel sign-in' }))

    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['signed_in', 'Antigravity is signed in.'],
    ['failed', 'The Google sign-in failed. Start sign-in again.'],
    ['expired', 'The Google sign-in expired. Start sign-in again.'],
    ['cancelled', 'Sign-in cancelled.'],
  ] as const)('reports the final state %s', (state, message) => {
    renderCard({ state, message, verification_url: null })

    expect(screen.getByRole('status')).toHaveTextContent(message)
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancel sign-in' })).toBeNull()
  })

  it('never stores or logs the pasted code', async () => {
    const storages = [globalThis.localStorage, globalThis.sessionStorage].filter(
      (storage): storage is Storage => typeof storage?.setItem === 'function'
    )
    const setItems = storages.map((storage) => vi.spyOn(storage, 'setItem'))
    const user = userEvent.setup()
    renderCard()

    await user.type(screen.getByRole('textbox', { name: 'Sign-in code or page address' }), CODE)
    await user.click(screen.getByRole('button', { name: 'Send code' }))

    for (const setItem of setItems) expect(setItem).not.toHaveBeenCalled()
    for (const storage of storages) expect(JSON.stringify({ ...storage })).not.toContain(CODE)
    for (const spy of consoleSpies) expect(spy).not.toHaveBeenCalled()
    for (const setItem of setItems) setItem.mockRestore()
  })

  it('never touches browser storage or the console in its source', () => {
    const source = readFileSync(
      join(process.cwd(), 'src', 'components/agent/config/PastedCodeCard.tsx'),
      'utf8'
    )
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})

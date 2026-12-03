import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { chatGptAuthorizeLink } from '@/components/agent/config/chatGptSignIn'
import { answer, axiosFailure } from '@/test/axiosAnswer'
import {
  CHATGPT_SIGN_IN_TOOL_FILE,
  CHATGPT_SIGN_IN_TOOL_URL,
  cancelChatGptLogin,
  createChatGptImportCode,
  disconnectChatGpt,
  getChatGptStatus,
  isDirectSignInRefused,
  startChatGptLogin,
} from './agent'
import { webClient } from './client'

const originalAdapter = webClient.defaults.adapter
let seen: InternalAxiosRequestConfig[] = []

function serve(status: number, data: unknown): void {
  const reply = answer(status, data)
  webClient.defaults.adapter = (config) => {
    seen.push(config)
    return reply(config)
  }
}

const STATUS_KEYS = [
  'account_saved',
  'authorised',
  'direct_sign_in',
  'email',
  'fingerprint',
  'login',
  'old_sign_in_removed',
  'plan_usage_allowed',
  'transferred',
]

beforeEach(() => {
  seen = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true, json: async () => ({ csrf_token: 'csrf' }) }))
  )
})

afterEach(() => {
  webClient.defaults.adapter = originalAdapter
  vi.unstubAllGlobals()
})

describe('the ChatGPT plan routes', () => {
  it('reads the status and keeps only the fields the contract names', async () => {
    serve(200, {
      status: 'success',
      data: {
        authorised: true,
        email: 'trader@example.com',
        fingerprint: '...9f2c sha256:0123456789ab',
        plan_usage_allowed: true,
        transferred: false,
        account_saved: true,
        direct_sign_in: true,
        old_sign_in_removed: false,
        login: { state: 'idle', flow_id: null, expires_at: null, message: '', state_param: 'S1' },
        refresh_token: 'rt_do_not_keep',
        access_token: 'at_do_not_keep',
        authorization_url: 'https://auth.openai.com/api/accounts/authorize?state=S2',
      },
    })

    const status = await getChatGptStatus()

    expect(seen[0]?.method).toBe('get')
    expect(seen[0]?.url).toBe('/agent/api/chatgpt/status')
    expect(Object.keys(status).sort()).toEqual(STATUS_KEYS)
    expect(Object.keys(status.login).sort()).toEqual(['expires_at', 'flow_id', 'message', 'state'])
    const kept = JSON.stringify(status)
    for (const secret of ['rt_do_not_keep', 'at_do_not_keep', 'S1', 'S2']) {
      expect(kept).not.toContain(secret)
    }
    expect(status.email).toBe('trader@example.com')
    expect(status.direct_sign_in).toBe(true)
    expect(status.account_saved).toBe(true)
  })

  it('reads a missing capability as the transferred sign-in and an unknown state as idle', async () => {
    serve(200, { authorised: false, fingerprint: '', login: { state: 'device_pending' } })

    const status = await getChatGptStatus()

    expect(status.direct_sign_in).toBe(false)
    expect(status.account_saved).toBe(false)
    expect(status.old_sign_in_removed).toBe(false)
    expect(status.plan_usage_allowed).toBe(false)
    expect(status.email).toBeNull()
    expect(status.login).toEqual({ state: 'idle', flow_id: null, expires_at: null, message: '' })
  })

  it('starts the direct sign-in and reads the page to open from the reply the route sends', async () => {
    const reply = JSON.parse(
      readFileSync(
        join(process.cwd(), 'src', 'api', 'fixtures', 'chatgpt-login-reply.json'),
        'utf8'
      )
    ) as {
      authorization_url: string
      flow_id: string
      expires_at: number
      data: Record<string, unknown>
    }
    expect(reply.data).not.toHaveProperty('authorization_url')
    serve(200, { ...reply, code_verifier: 'verifier_do_not_keep' })

    const started = await startChatGptLogin()

    expect(seen[0]?.method).toBe('post')
    expect(seen[0]?.url).toBe('/agent/api/chatgpt/login')
    expect(JSON.parse(String(seen[0]?.data))).toEqual({})
    expect(started).toEqual({
      authorization_url: reply.authorization_url,
      flow_id: reply.flow_id,
      expires_at: reply.expires_at,
    })
    expect(chatGptAuthorizeLink(started.authorization_url)).toBe(reply.authorization_url)
  })

  it('still reads a start whose fields are nested under data', async () => {
    serve(200, {
      status: 'success',
      data: {
        authorization_url: 'https://auth.openai.com/api/accounts/authorize?x=1',
        flow_id: 'f1',
        expires_at: 1_800_000_900,
      },
    })

    await expect(startChatGptLogin()).resolves.toEqual({
      authorization_url: 'https://auth.openai.com/api/accounts/authorize?x=1',
      flow_id: 'f1',
      expires_at: 1_800_000_900,
    })
  })

  it('knows a refused direct start from any other failure', async () => {
    const refused = await axiosFailure(
      (adapter) => {
        webClient.defaults.adapter = adapter
        return startChatGptLogin()
      },
      403,
      { status: 'error', message: 'Sign in on your own computer and transfer it.' }
    )
    const broken = await axiosFailure(
      (adapter) => {
        webClient.defaults.adapter = adapter
        return startChatGptLogin()
      },
      502,
      { status: 'error', message: 'OpenAI did not answer.' }
    )

    expect(isDirectSignInRefused(refused)).toBe(true)
    expect(isDirectSignInRefused(broken)).toBe(false)
    expect(isDirectSignInRefused(new Error('network'))).toBe(false)
    expect(isDirectSignInRefused(null)).toBe(false)
  })

  it('cancels and reads the login back', async () => {
    serve(200, {
      status: 'success',
      data: { state: 'cancelled', flow_id: 'f1', expires_at: null, message: 'Sign-in cancelled.' },
    })

    const login = await cancelChatGptLogin()

    expect(seen[0]?.method).toBe('post')
    expect(seen[0]?.url).toBe('/agent/api/chatgpt/cancel')
    expect(login.state).toBe('cancelled')
  })

  it('makes an import code and refuses a reply without one', async () => {
    serve(200, { status: 'success', data: { code: 'K7QD-M2XP', expires_at: 1_800_000_600 } })
    await expect(createChatGptImportCode()).resolves.toEqual({
      code: 'K7QD-M2XP',
      expires_at: 1_800_000_600,
    })
    expect(seen[0]?.method).toBe('post')
    expect(seen[0]?.url).toBe('/agent/api/chatgpt/import-code')

    serve(200, { status: 'success', data: { code: '', expires_at: 1_800_000_600 } })
    await expect(createChatGptImportCode()).rejects.toThrow()
  })

  it('disconnects, and reads an unconfirmed revocation as not revoked', async () => {
    serve(200, {
      status: 'success',
      removed: true,
      revoked: true,
      transferred: false,
      message: 'Disconnected.',
    })
    await expect(disconnectChatGpt()).resolves.toEqual({ revoked: true, message: 'Disconnected.' })
    expect(seen[0]?.method).toBe('delete')
    expect(seen[0]?.url).toBe('/agent/api/chatgpt/session')
    expect(JSON.parse(String(seen[0]?.data))).toEqual({ forget_account: false })

    serve(200, { status: 'success', removed: true, message: 'Disconnected.' })
    await expect(disconnectChatGpt()).resolves.toEqual({ revoked: false, message: 'Disconnected.' })
  })

  it('asks the server to remove the saved account only when told to', async () => {
    serve(200, { status: 'success', removed: true, revoked: true, message: 'Removed.' })

    await disconnectChatGpt({ forgetAccount: true })

    expect(seen[0]?.method).toBe('delete')
    expect(JSON.parse(String(seen[0]?.data))).toEqual({ forget_account: true })
  })

  it('offers the sign-in tool from this server', () => {
    expect(CHATGPT_SIGN_IN_TOOL_URL).toBe('/agent/api/chatgpt/sign-in-tool')
    expect(CHATGPT_SIGN_IN_TOOL_FILE).toBe('chatgpt_sign_in.py')
  })

  it('never touches browser storage or the console', () => {
    const source = readFileSync(join(process.cwd(), 'src', 'api', 'agent.ts'), 'utf8')
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})

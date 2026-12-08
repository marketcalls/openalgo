import { describe, expect, it } from 'vitest'
import {
  chatGptAuthorizeLink,
  isPlainHttpRemote,
  serverSentence,
  signInToolCommand,
} from './chatGptSignIn'

const DOCUMENTED = {
  client_id: 'dynamic_agent_client',
  agent_name_hint: 'openalgo',
  ext_agent_host_id: 'urn:uuid:7b1c0a52-8f43-4b6e-9a51-2f0c6d1e9b11',
  response_type: 'code',
  redirect_uri: 'http://127.0.0.1:1455/auth/callback',
  scope: 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
  resource: 'https://api.openai.com/v1',
  state: 'state-value',
  nonce: 'nonce-value',
  code_challenge: 'challenge-value',
  code_challenge_method: 'S256',
}

function authorizeUrl(
  overrides: Record<string, string | null> = {},
  base = 'https://auth.openai.com/api/accounts/authorize'
): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries({ ...DOCUMENTED, ...overrides })) {
    if (value !== null) params.set(key, value)
  }
  return `${base}?${params}`
}

describe('chatGptAuthorizeLink', () => {
  it('accepts the documented authorize request', () => {
    const url = authorizeUrl()
    expect(chatGptAuthorizeLink(url)).toBe(url)
  })

  it('accepts a later sign-in on another loopback port', () => {
    const url = authorizeUrl({ redirect_uri: 'http://127.0.0.1:54321/auth/callback' })
    expect(chatGptAuthorizeLink(url)).toBe(url)
  })

  it.each([
    ['plain http', authorizeUrl({}, 'http://auth.openai.com/api/accounts/authorize')],
    [
      'a lookalike host',
      authorizeUrl({}, 'https://auth.openai.com.evil.example/api/accounts/authorize'),
    ],
    ['another path', authorizeUrl({}, 'https://auth.openai.com/oauth/authorize')],
    ['a port', authorizeUrl({}, 'https://auth.openai.com:8443/api/accounts/authorize')],
    ['credentials', authorizeUrl({}, 'https://user:pass@auth.openai.com/api/accounts/authorize')],
    ['a localhost callback', authorizeUrl({ redirect_uri: 'http://localhost:1455/auth/callback' })],
    ['an https callback', authorizeUrl({ redirect_uri: 'https://127.0.0.1:1455/auth/callback' })],
    ['a remote callback', authorizeUrl({ redirect_uri: 'http://203.0.113.5:1455/auth/callback' })],
    ['another callback path', authorizeUrl({ redirect_uri: 'http://127.0.0.1:1455/callback' })],
    ['no callback', authorizeUrl({ redirect_uri: null })],
    ['a plain PKCE challenge', authorizeUrl({ code_challenge_method: 'plain' })],
    ['no PKCE challenge', authorizeUrl({ code_challenge: null })],
    ['no direct scope', authorizeUrl({ scope: 'openid profile email offline_access' })],
  ])('refuses %s', (_name, url) => {
    expect(chatGptAuthorizeLink(url)).toBeNull()
  })

  it('refuses two callbacks, a fragment and anything that is not an address', () => {
    expect(
      chatGptAuthorizeLink(
        `${authorizeUrl()}&redirect_uri=http%3A%2F%2F127.0.0.1%3A9%2Fauth%2Fcallback`
      )
    ).toBeNull()
    expect(chatGptAuthorizeLink(`${authorizeUrl()}#x`)).toBeNull()
    expect(chatGptAuthorizeLink('javascript:alert(1)')).toBeNull()
    expect(chatGptAuthorizeLink('')).toBeNull()
    expect(chatGptAuthorizeLink(null)).toBeNull()
    expect(chatGptAuthorizeLink(undefined)).toBeNull()
  })
})

describe('signInToolCommand', () => {
  it('runs the downloaded tool against the address this page was reached on', () => {
    expect(signInToolCommand('https://algo.example.com')).toBe(
      'python3 chatgpt_sign_in.py --server https://algo.example.com'
    )
  })
})

describe('isPlainHttpRemote', () => {
  it.each([
    ['http://192.168.1.10:5000', true],
    ['http://algo.example.com', true],
    ['https://algo.example.com', false],
    ['http://127.0.0.1:5000', false],
    ['http://localhost:5000', false],
    ['http://[::1]:5000', false],
    ['not an address', false],
  ])('%s is %s', (origin, expected) => {
    expect(isPlainHttpRemote(origin)).toBe(expected)
  })
})

describe('serverSentence', () => {
  it('reads only the server sentence, never a transport message', () => {
    expect(serverSentence({ response: { data: { message: ' Try again. ' } } })).toBe('Try again.')
    expect(serverSentence(new Error('Request failed with status code 500'))).toBeNull()
    expect(serverSentence({ response: { data: { message: '  ' } } })).toBeNull()
    expect(serverSentence(null)).toBeNull()
  })
})

import { CHATGPT_SIGN_IN_TOOL_FILE, type ChatGptLogin, type ChatGptStatus } from '@/api/agent'

const AUTHORIZE_PAGE = 'https://auth.openai.com/api/accounts/authorize'
const DIRECT_SCOPE = 'chatgpt.tokens.use.direct'
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]'])

function isLoopbackCallback(value: string | null): boolean {
  if (!value) return false
  try {
    const url = new URL(value)
    return (
      url.protocol === 'http:' &&
      url.hostname === '127.0.0.1' &&
      url.pathname === '/auth/callback' &&
      !url.username &&
      !url.password
    )
  } catch {
    return false
  }
}

/**
 * OpenAI's authorize page, or null when the address is anything else.
 *
 * Sign in with ChatGPT requires PKCE S256, the `chatgpt.tokens.use.direct`
 * scope and a callback on `http://127.0.0.1:<port>/auth/callback`, never
 * `localhost` (developers.openai.com/siwc/token-sharing-open-source/sign-in,
 * read 4 Dec 2026). The server builds the address; this is the second check
 * before a browser tab is sent there.
 */
export function chatGptAuthorizeLink(value: string | null | undefined): string | null {
  if (!value?.startsWith(`${AUTHORIZE_PAGE}?`)) return null
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (`${url.origin}${url.pathname}` !== AUTHORIZE_PAGE || url.username || url.password) return null
  if (url.hash) return null
  const params = url.searchParams
  if (params.get('code_challenge_method') !== 'S256' || !params.get('code_challenge')) return null
  if (!(params.get('scope') ?? '').split(' ').includes(DIRECT_SCOPE)) return null
  const callbacks = params.getAll('redirect_uri')
  if (callbacks.length !== 1 || !isLoopbackCallback(callbacks[0] ?? null)) return null
  return url.href
}

/** The command that runs the downloaded sign-in tool against this server. */
export function signInToolCommand(origin: string): string {
  return `python3 ${CHATGPT_SIGN_IN_TOOL_FILE} --server ${origin}`
}

/** True when the page was reached over plain http from another machine. */
export function isPlainHttpRemote(origin: string): boolean {
  try {
    const url = new URL(origin)
    return url.protocol === 'http:' && !LOOPBACK_HOSTS.has(url.hostname)
  } catch {
    return false
  }
}

/** The server's own sentence for a failed call, or null; never a transport error or status code. */
export function serverSentence(error: unknown): string | null {
  const message = (error as { response?: { data?: { message?: unknown } } } | null | undefined)
    ?.response?.data?.message
  return typeof message === 'string' && message.trim() ? message.trim() : null
}

export type ChatGptPanelState =
  | 'loading'
  | 'unavailable'
  | 'waiting'
  | 'signed_in'
  | 'signed_out'
  | 'transfer'

export interface ChatGptPanelInput {
  status: ChatGptStatus | undefined
  isError: boolean
  /** The server refused to start the direct sign-in for this browser. */
  directRefused: boolean
}

export function chatGptPanelState({
  status,
  isError,
  directRefused,
}: ChatGptPanelInput): ChatGptPanelState {
  if (!status) return isError ? 'unavailable' : 'loading'
  if (status.login.state === 'pending') return 'waiting'
  if (status.authorised) return 'signed_in'
  return status.direct_sign_in && !directRefused ? 'signed_out' : 'transfer'
}

/** The sentence for how the last direct sign-in ended, or null when there is nothing to report. */
export function loginOutcome(login: ChatGptLogin): string | null {
  const own = login.message.trim()
  switch (login.state) {
    case 'failed':
      return own || 'The ChatGPT sign-in did not complete. Continue with ChatGPT to try again.'
    case 'expired':
      return (
        own ||
        'The sign-in was not finished in time, so it stopped. Continue with ChatGPT to start again.'
      )
    case 'cancelled':
      return own || 'Sign-in cancelled.'
    default:
      return null
  }
}

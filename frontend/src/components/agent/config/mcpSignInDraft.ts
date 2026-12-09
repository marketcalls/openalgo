import type { McpAuthMethod, McpOwnClient } from '@/api/agentMcp'
import type { HeaderDraft } from './mcpHeaders'

export const METHOD_LABEL: Record<McpAuthMethod, string> = {
  oauth: 'Sign in (OAuth)',
  header: 'API key or token in a header',
  none: 'No sign-in',
}

export const METHOD_TEXT: Record<McpAuthMethod, string> = {
  oauth: 'Sign in at the service in a new tab. OpenAlgo keeps the sign-in and renews it.',
  header: 'A key or token from the service, sent in a header with every call.',
  none: 'The server answers anyone who has its address.',
}

export type OAuthClientChoice = 'register' | 'own'

export const CLIENT_LABEL: Record<OAuthClientChoice, string> = {
  register: 'Automatic registration (DCR)',
  own: 'Your own OAuth client',
}

/** The sign-in a form is about to save, before it is sent. */
export interface SignInDraft {
  method: McpAuthMethod
  client: OAuthClientChoice
  clientId: string
  clientSecret: string
  headers: HeaderDraft[]
}

/** The trader's own client to send, or undefined when OpenAlgo registers itself. */
export function ownClientOf(draft: SignInDraft): McpOwnClient | undefined {
  if (draft.method !== 'oauth' || draft.client !== 'own') return undefined
  const secret = draft.clientSecret.trim()
  return { id: draft.clientId.trim(), ...(secret ? { secret } : {}) }
}

/** Why the sign-in part of a form cannot be sent, or null. */
export function signInDraftProblem(draft: SignInDraft): string | null {
  if (draft.method === 'oauth' && draft.client === 'own' && !draft.clientId.trim())
    return "Enter your OAuth client's ID, as the service shows it."
  if (draft.method === 'header' && !draft.headers.some((row) => row.name.trim()))
    return 'Add the header that carries the key, and its value.'
  return null
}

import type { McpAuthMethod, McpOwnClient } from '@/api/agentMcp'
import type { HeaderDraft } from './mcpHeaders'

export const METHOD_LABEL: Record<McpAuthMethod, string> = {
  oauth: 'Sign in (OAuth)',
  auto: 'Auto-connect',
  header: 'API key or token in a header',
  none: 'No sign-in',
}

export const AUTO_CONNECT_TEXT =
  'OpenAlgo gets its own access with a client ID and secret you created at the service. No one signs in.'

export const METHOD_TEXT: Record<McpAuthMethod, string> = {
  oauth: 'Sign in at the service in a new tab. OpenAlgo keeps the sign-in and renews it.',
  auto: AUTO_CONNECT_TEXT,
  header: 'A key or token from the service, sent in a header with every call.',
  none: 'The server answers anyone who has its address.',
}

export type OAuthClientChoice = 'cimd' | 'register' | 'own'

export const CLIENT_LABEL: Record<OAuthClientChoice, string> = {
  cimd: "OpenAlgo's client (CIMD)",
  register: 'Automatic registration (DCR)',
  own: 'Your own OAuth client',
}

export const NEEDS_PUBLIC_ADDRESS = 'Needs OpenAlgo at a public https address'

/** What a server's sign-in offers, as OpenAlgo found it. */
export interface ClientOffer {
  /** OpenAlgo can register itself. */
  registration: boolean
  /** The sign-in server takes a client ID metadata document. */
  clientDocument: boolean
  /** OpenAlgo is at a public https address, so its client document can be read. */
  clientDocumentReady: boolean
}

/** The client to sign in as by default: OpenAlgo's published one, else registration, else the trader's own. */
export function defaultClient(offer: ClientOffer): OAuthClientChoice {
  if (offer.clientDocument && offer.clientDocumentReady) return 'cimd'
  if (offer.registration) return 'register'
  return 'own'
}

/** The sign-in a form is about to save, before it is sent. */
export interface SignInDraft {
  method: McpAuthMethod
  client: OAuthClientChoice
  clientId: string
  clientSecret: string
  headers: HeaderDraft[]
}

/** The trader's own client to send, or undefined when OpenAlgo signs in as a client of its own. */
export function ownClientOf(draft: SignInDraft): McpOwnClient | undefined {
  const own = draft.method === 'auto' || (draft.method === 'oauth' && draft.client === 'own')
  if (!own) return undefined
  const secret = draft.clientSecret.trim()
  return { id: draft.clientId.trim(), ...(secret ? { secret } : {}) }
}

/** Whether the draft signs in as OpenAlgo's published client. */
export function usesClientDocument(draft: SignInDraft): boolean {
  return draft.method === 'oauth' && draft.client === 'cimd'
}

/** Why the sign-in part of a form cannot be sent, or null. */
export function signInDraftProblem(draft: SignInDraft): string | null {
  if (draft.method === 'auto' && (!draft.clientId.trim() || !draft.clientSecret.trim()))
    return 'Enter the client ID and secret you created at the service.'
  if (draft.method === 'oauth' && draft.client === 'own' && !draft.clientId.trim())
    return "Enter your OAuth client's ID, as the service shows it."
  if (draft.method === 'header' && !draft.headers.some((row) => row.name.trim()))
    return 'Add the header that carries the key, and its value.'
  return null
}

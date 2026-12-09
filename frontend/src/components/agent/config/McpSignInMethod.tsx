import { useId } from 'react'
import type { McpAuthMethod, McpOwnClient } from '@/api/agentMcp'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { McpHeaderRows, SecretInput } from './McpHeaderRows'
import type { HeaderDraft } from './mcpHeaders'

export const METHOD_LABEL: Record<McpAuthMethod, string> = {
  oauth: 'Sign in (OAuth)',
  header: 'API key or token in a header',
  none: 'No sign-in',
}

export type OAuthClientChoice = 'register' | 'own'

export const CLIENT_LABEL: Record<OAuthClientChoice, string> = {
  register: 'OpenAlgo registers itself (DCR)',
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

/**
 * How a custom connector signs in: the method, and for OAuth which client,
 * or for a key the header that carries it. Secrets are typed into password
 * fields and never shown again.
 */
export function McpSignInMethodFields({
  draft,
  update,
  host,
  registration,
  disabled,
}: {
  draft: SignInDraft
  update: (patch: Partial<SignInDraft>) => void
  /** Where the sign-in happens, to name it. */
  host: string
  /** OpenAlgo can register itself with this server's sign-in. */
  registration: boolean
  disabled: boolean
}) {
  const methodId = useId()
  const clientId = useId()
  const idId = useId()
  const secretId = useId()
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <Label htmlFor={methodId}>Sign-in method</Label>
        <Select
          value={draft.method}
          disabled={disabled}
          onValueChange={(value) => update({ method: value as McpAuthMethod })}
        >
          <SelectTrigger id={methodId} className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(['oauth', 'header', 'none'] as const).map((method) => (
              <SelectItem key={method} value={method}>
                {METHOD_LABEL[method]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {draft.method === 'oauth' && host ? (
          <p className="text-xs text-muted-foreground">
            You sign in at {host} in a new tab. OpenAlgo keeps the sign-in encrypted and renews it
            on its own.
          </p>
        ) : null}
      </div>

      {draft.method === 'oauth' ? (
        <div className="space-y-1">
          <Label htmlFor={clientId}>OAuth client</Label>
          <Select
            value={draft.client}
            disabled={disabled}
            onValueChange={(value) => update({ client: value as OAuthClientChoice })}
          >
            <SelectTrigger id={clientId} className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="register" disabled={!registration}>
                {CLIENT_LABEL.register}
              </SelectItem>
              <SelectItem value="own">{CLIENT_LABEL.own}</SelectItem>
            </SelectContent>
          </Select>
          {registration ? null : (
            <p className="text-xs text-muted-foreground">
              This server does not let apps register themselves. Create an OAuth client at the
              service, with OpenAlgo's sign-in return address, and enter it here.
            </p>
          )}
        </div>
      ) : null}

      {draft.method === 'oauth' && draft.client === 'own' ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor={idId}>Client ID</Label>
            <Input
              id={idId}
              value={draft.clientId}
              disabled={disabled}
              autoComplete="off"
              spellCheck={false}
              className="font-mono text-xs"
              onChange={(event) => update({ clientId: event.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor={secretId}>Client secret (if it has one)</Label>
            <SecretInput
              id={secretId}
              initial={draft.clientSecret}
              disabled={disabled}
              className="font-mono text-xs"
              onValue={(clientSecret) => update({ clientSecret })}
            />
          </div>
        </div>
      ) : null}

      <div className="space-y-2">
        <p className="text-sm font-medium">
          {draft.method === 'header' ? 'Headers' : 'Extra headers (optional)'}
        </p>
        <p className="text-xs text-muted-foreground">
          {draft.method === 'header'
            ? 'The header that carries your key, and any others the server needs. Values are stored encrypted and never shown again.'
            : 'Any other headers the server needs. Values are stored encrypted and never shown again.'}
        </p>
        <McpHeaderRows
          rows={draft.headers}
          disabled={disabled}
          onChange={(headers) => update({ headers })}
        />
      </div>
    </div>
  )
}

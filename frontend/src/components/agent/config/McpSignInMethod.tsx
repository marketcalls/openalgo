import { Info } from 'lucide-react'
import { useId } from 'react'
import type { McpAuthMethod } from '@/api/agentMcp'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { McpHeaderRows, SecretInput } from './McpHeaderRows'
import {
  CLIENT_LABEL,
  METHOD_LABEL,
  METHOD_TEXT,
  type OAuthClientChoice,
  type SignInDraft,
} from './mcpSignInDraft'

/** A small (i) that explains a field in a tooltip. */
export function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={text}
          className="inline-flex text-muted-foreground hover:text-foreground"
        >
          <Info className="h-3.5 w-3.5" aria-hidden />
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{text}</TooltipContent>
    </Tooltip>
  )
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
  showMethod = true,
  detected,
}: {
  draft: SignInDraft
  update: (patch: Partial<SignInDraft>) => void
  /** Where the sign-in happens, to name it. */
  host: string
  /** OpenAlgo can register itself with this server's sign-in. */
  registration: boolean
  disabled: boolean
  /** False when the method was chosen elsewhere, as on the Configuration tab. */
  showMethod?: boolean
  /** The method the server asked for when OpenAlgo looked at it. */
  detected?: McpAuthMethod
}) {
  const methodId = useId()
  const clientId = useId()
  const idId = useId()
  const secretId = useId()
  return (
    <div className="space-y-4">
      {showMethod ? (
        <div className="space-y-1">
          <div className="flex items-center gap-1">
            <Label htmlFor={methodId}>Sign-in method</Label>
            <InfoTip text="How OpenAlgo proves who it is to the server." />
          </div>
          <Select
            value={draft.method}
            disabled={disabled}
            onValueChange={(value) => update({ method: value as McpAuthMethod })}
          >
            <SelectTrigger id={methodId} className="w-full">
              <SelectValue>{METHOD_LABEL[draft.method]}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {(['oauth', 'header', 'none'] as const).map((method) => (
                <SelectItem key={method} value={method} textValue={METHOD_LABEL[method]}>
                  <span className="flex flex-col gap-0.5">
                    <span className="flex items-center gap-2">
                      {METHOD_LABEL[method]}
                      {method === detected ? (
                        <span className="rounded bg-muted px-1.5 text-[11px] text-muted-foreground">
                          Detected
                        </span>
                      ) : null}
                    </span>
                    <span className="text-xs text-muted-foreground">{METHOD_TEXT[method]}</span>
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      ) : null}
      {draft.method === 'oauth' && host ? (
        <p className="text-xs text-muted-foreground">
          You sign in at {host} in a new tab. OpenAlgo keeps the sign-in encrypted and renews it on
          its own.
        </p>
      ) : null}

      {draft.method === 'oauth' ? (
        <div className="space-y-1">
          <div className="flex items-center gap-1">
            <Label htmlFor={clientId}>OAuth client</Label>
            <InfoTip text="The app OpenAlgo signs in as: one it registers on its own, or one you created at the service." />
          </div>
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

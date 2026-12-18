import { type FormEvent, useState } from 'react'
import { type EngineSignInFlow, isLiveSignIn } from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DeviceCodeCard } from './DeviceCodeCard'
import { allowedSignInLink } from './deviceSignIn'

function expiryTime(expiresAt: number | null): string | null {
  if (typeof expiresAt !== 'number' || !Number.isFinite(expiresAt)) return null
  return new Date(expiresAt * 1000).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  })
}

interface CodeFormProps {
  account: string
  sending: boolean
  cancelling: boolean
  onSend: (code: string) => void
}

function CodeForm({ account, sending, cancelling, onSend }: CodeFormProps) {
  const [pasted, setPasted] = useState('')
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const code = pasted.trim()
    if (!code) return
    setPasted('')
    onSend(code)
  }
  return (
    <form className="space-y-2" onSubmit={submit}>
      <Input
        value={pasted}
        onChange={(event) => setPasted(event.target.value)}
        aria-label="Sign-in code or page address"
        placeholder={`Code, or the full address of the page ${account} ends on`}
        autoComplete="off"
        spellCheck={false}
        disabled={sending || cancelling}
      />
      <Button type="submit" size="sm" disabled={!pasted.trim() || sending || cancelling}>
        {sending ? 'Sending' : 'Send code'}
      </Button>
    </form>
  )
}

export interface PastedCodeCardProps {
  title: string
  /** Who the CLI signs in to, as sentences name it ("Google"). */
  account: string
  flow: EngineSignInFlow
  linkHosts: readonly string[]
  sending: boolean
  /** The server's sentence for a code it refused, or null. */
  sendError: string | null
  onSend: (code: string) => void
  onCancel: () => void
  cancelling: boolean
}

export function PastedCodeCard({
  title,
  account,
  flow,
  linkHosts,
  sending,
  sendError,
  onSend,
  onCancel,
  cancelling,
}: PastedCodeCardProps) {
  if (!isLiveSignIn(flow.state)) {
    return (
      <DeviceCodeCard
        title={title}
        flow={flow}
        linkHosts={linkHosts}
        onCancel={onCancel}
        cancelling={cancelling}
      />
    )
  }

  const link = flow.state === 'pending' ? allowedSignInLink(flow.verification_url, linkHosts) : null
  const refused = flow.verification_url !== null && link === null
  const expiry = expiryTime(flow.expires_at)

  return (
    <div className="space-y-3 rounded-lg border border-border bg-muted/40 p-4">
      <p className="text-sm font-medium">
        Sign in to {title} with {account}
      </p>

      {flow.state === 'starting' ? (
        <p className="text-sm text-muted-foreground">
          Starting {title}'s sign-in on the machine running OpenAlgo. The {account} link appears
          here when it is ready, which can take up to a minute and a half.
        </p>
      ) : null}

      {refused ? (
        <p className="text-sm text-destructive">
          {title} printed a sign-in link that is not on {account}'s own site, so OpenAlgo is not
          showing it. Cancel this sign-in and try again.
        </p>
      ) : null}

      {link ? (
        <>
          <div className="space-y-1">
            <Button asChild size="sm">
              <a href={link.href} target="_blank" rel="noopener noreferrer">
                Open {account} sign-in
              </a>
            </Button>
            <p className="text-xs text-muted-foreground">It opens {link.hostname} in a new tab.</p>
          </div>
          <p className="text-sm text-muted-foreground">
            Sign in on the page {account} opens. Then paste the code it shows, or the full address
            of the page you end on, here.
          </p>
          <CodeForm account={account} sending={sending} cancelling={cancelling} onSend={onSend} />
          {sendError ? (
            <p role="alert" className="text-sm text-destructive">
              {sendError}
            </p>
          ) : null}
          {expiry ? (
            <p className="text-xs text-muted-foreground">Sign-in expires at {expiry}</p>
          ) : null}
        </>
      ) : null}

      {flow.state === 'verifying' ? (
        <p className="text-sm text-muted-foreground">
          Checking the code with {account}. This section updates on its own.
        </p>
      ) : null}

      <Button type="button" size="sm" variant="outline" disabled={cancelling} onClick={onCancel}>
        {cancelling ? 'Cancelling' : 'Cancel sign-in'}
      </Button>
    </div>
  )
}

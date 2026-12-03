import { useEffect, useState } from 'react'
import { type EngineSignInFlow, isLiveSignIn } from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { CopyButton } from './CopyButton'
import { allowedSignInLink, secondsLeft } from './deviceSignIn'

const TICK_MS = 1000

function formatCountdown(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`
}

function linkText(url: URL): string {
  return url.pathname === '/' ? url.hostname : `${url.hostname}${url.pathname}`
}

function fallbackSentence(title: string, state: EngineSignInFlow['state']): string | null {
  switch (state) {
    case 'signed_in':
      return `${title} is signed in.`
    case 'cancelled':
      return 'Sign-in cancelled.'
    case 'expired':
      return 'The code was not entered in time, so it stopped working. Sign in again for a new code.'
    case 'failed':
      return `${title} could not be signed in.`
    default:
      return null
  }
}

function finalSentence(title: string, flow: EngineSignInFlow): string | null {
  const fallback = fallbackSentence(title, flow.state)
  return fallback === null ? null : flow.message.trim() || fallback
}

function FinalState({ title, flow }: { title: string; flow: EngineSignInFlow }) {
  const sentence = finalSentence(title, flow)
  if (!sentence) return null
  return (
    <output
      className={cn(
        'block rounded-md border px-3 py-2 text-sm',
        flow.state === 'failed'
          ? 'border-destructive/50 text-destructive'
          : 'border-border text-muted-foreground'
      )}
    >
      {sentence}
    </output>
  )
}

function Countdown({ expiresAt }: { expiresAt: number | null }) {
  const [now, setNow] = useState(() => Date.now())
  const ticking = expiresAt !== null

  useEffect(() => {
    if (!ticking) return
    const timer = window.setInterval(() => setNow(Date.now()), TICK_MS)
    return () => window.clearInterval(timer)
  }, [ticking])

  const remaining = secondsLeft(expiresAt, now)
  if (remaining === null) return null
  return (
    <p className="text-xs tabular-nums text-muted-foreground">
      {remaining > 0
        ? `Expires in ${formatCountdown(remaining)}`
        : 'This code has expired. Cancel and start again.'}
    </p>
  )
}

function SignInSteps({ link, userCode }: { link: URL; userCode: string | null }) {
  return (
    <>
      <ol className="list-decimal space-y-2 pl-5 text-sm">
        <li>
          Open{' '}
          <a
            href={link.href}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium break-all underline underline-offset-4"
          >
            {linkText(link)}
          </a>
          . It opens in a new tab.
        </li>
        {userCode ? (
          <li>
            Enter this code there:
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <span className="font-mono text-2xl font-semibold tracking-wider break-all select-all">
                {userCode}
              </span>
              <CopyButton text={userCode} label="Copy code" />
            </div>
          </li>
        ) : (
          <li>Finish signing in on that page.</li>
        )}
        <li>Come back here. This section notices on its own within a few seconds.</li>
      </ol>
      {userCode ? (
        <p className="text-xs text-muted-foreground">
          Enter this code only on the page above. If anything else asks you for it, cancel.
        </p>
      ) : null}
    </>
  )
}

export interface DeviceCodeCardProps {
  title: string
  flow: EngineSignInFlow
  linkHosts: readonly string[]
  onCancel: () => void
  cancelling: boolean
}

export function DeviceCodeCard({
  title,
  flow,
  linkHosts,
  onCancel,
  cancelling,
}: DeviceCodeCardProps) {
  if (!isLiveSignIn(flow.state)) return <FinalState title={title} flow={flow} />

  const link = allowedSignInLink(flow.verification_url, linkHosts)
  const refused = flow.verification_url !== null && link === null

  return (
    <div className="space-y-3 rounded-lg border border-border bg-muted/40 p-4">
      <p className="text-sm font-medium">Sign in to {title}</p>

      {refused ? (
        <p className="text-sm text-destructive">
          {title} printed a sign-in link that is not on its vendor's own site, so OpenAlgo is not
          showing the link or its code. Cancel this sign-in and try again.
        </p>
      ) : null}

      {link ? <SignInSteps link={link} userCode={flow.user_code} /> : null}

      {!refused && !link ? (
        <p className="text-sm text-muted-foreground">
          Waiting for {title} to show its sign-in link on the machine running OpenAlgo.
        </p>
      ) : null}

      {refused ? null : <Countdown expiresAt={flow.expires_at} />}

      <Button type="button" size="sm" variant="outline" disabled={cancelling} onClick={onCancel}>
        {cancelling ? 'Cancelling' : 'Cancel sign-in'}
      </Button>
    </div>
  )
}

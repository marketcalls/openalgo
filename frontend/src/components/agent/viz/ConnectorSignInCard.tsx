import { useState } from 'react'
import { Link } from 'react-router'
import { MCP_KEY_PATTERN } from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { McpSignInProgress, useMcpSignIn } from '../config/McpSignIn'
import { connectorPagePathFor, isConnectorPage } from '../config/mcpConnectors'

/** The `Viz` kind of the card a turn shows when a connector needs the trader to sign in. */
export const CONNECTOR_SIGN_IN_VIZ = 'connector_sign_in'

interface Card {
  key: string | null
  title: string
  expired: boolean
  page: string
}

function cardOf(spec: Record<string, unknown>, fallbackTitle: string): Card | null {
  const page = spec.page
  if (!isConnectorPage(page)) return null
  const title = typeof spec.title === 'string' && spec.title ? spec.title : fallbackTitle
  const key =
    typeof spec.key === 'string' &&
    MCP_KEY_PATTERN.test(spec.key) &&
    page === connectorPagePathFor('custom', spec.key)
      ? spec.key
      : null
  return { key, title: title || 'This connector', expired: spec.state === 'expired', page }
}

function SignInHere({ card, signInKey }: { card: Card; signInKey: string }) {
  const [signedIn, setSignedIn] = useState(false)
  const target = { key: signInKey, title: card.title }
  const signIn = useMcpSignIn(target, () => setSignedIn(true))
  if (signedIn) {
    return (
      <p role="status" className="text-sm">
        Signed in to {card.title}. Ask again.
      </p>
    )
  }
  const busy = signIn.start.isPending || signIn.flow?.state === 'waiting'
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" disabled={busy} onClick={() => signIn.start.mutate()}>
          {card.expired ? 'Reconnect' : 'Sign in'}
        </Button>
        <Link to={card.page} className="text-xs underline underline-offset-4">
          Open the connector's page
        </Link>
      </div>
      <McpSignInProgress connector={target} signIn={signIn} />
    </div>
  )
}

/**
 * A connector the agent tried to use has no working sign-in. The card says
 * so in plain text and offers the sign-in in a new tab, or the connector's
 * page; it sends nothing to the agent. A page that is not a connector's is
 * not linked, and a sign-in starts only for the connector that page names.
 */
export function ConnectorSignInCard({
  spec,
  title,
  className,
}: {
  spec: Record<string, unknown>
  title: string
  className?: string
}) {
  const card = cardOf(spec, title)
  if (!card) return null
  return (
    <div
      className={cn(
        'space-y-3 rounded-lg border border-amber-500/40 bg-amber-500/5 px-4 py-3',
        className
      )}
    >
      <p className="text-sm">
        {card.expired
          ? `OpenAlgo lost access to ${card.title}: its sign-in stopped working. Reconnect, then ask again.`
          : `${card.title} needs you to sign in before the agent can use it. Sign in, then ask again.`}
      </p>
      {card.key ? (
        <SignInHere card={card} signInKey={card.key} />
      ) : (
        <Button asChild size="sm" variant="outline">
          <Link to={card.page}>
            {card.expired ? `Reconnect ${card.title}` : `Sign in to ${card.title}`}
          </Link>
        </Button>
      )}
    </div>
  )
}

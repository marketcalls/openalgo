import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { isConnectorPage } from '../config/mcpConnectors'

/** The `Viz` kind of the card a turn shows when a connector needs the trader to sign in. */
export const CONNECTOR_SIGN_IN_VIZ = 'connector_sign_in'

interface Card {
  title: string
  expired: boolean
  page: string
}

function cardOf(spec: Record<string, unknown>, fallbackTitle: string): Card | null {
  const page = spec.page
  if (!isConnectorPage(page)) return null
  const title = typeof spec.title === 'string' && spec.title ? spec.title : fallbackTitle
  return { title: title || 'This connector', expired: spec.state === 'expired', page }
}

/**
 * A connector the agent tried to use has no working sign-in. The card says
 * so in plain text and links to the connector's page, where the trader signs
 * in; it sends nothing itself. A page that is not a connector's is not linked.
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
        'flex flex-wrap items-center gap-3 rounded-lg border border-amber-500/40 bg-amber-500/5 px-4 py-3',
        className
      )}
    >
      <p className="min-w-0 flex-1 text-sm">
        {card.expired
          ? `OpenAlgo lost access to ${card.title}: its sign-in stopped working. Reconnect it, then ask again.`
          : `${card.title} needs you to sign in before the agent can use it. Sign in, then ask again.`}
      </p>
      <Button asChild size="sm" variant="outline">
        <Link to={card.page}>
          {card.expired ? `Reconnect ${card.title}` : `Sign in to ${card.title}`}
        </Link>
      </Button>
    </div>
  )
}

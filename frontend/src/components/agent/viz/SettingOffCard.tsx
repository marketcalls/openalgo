import { ToggleLeft } from 'lucide-react'
import { Link, type To, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** The `Viz` kind of the card a turn shows when one of the trader's switches keeps an ability off. */
export const SETTING_OFF_VIZ = 'setting_off'

interface Card {
  ability: string
  name: string
  where: string
  /** The page the button opens; null when it is not known, and then there is no button. */
  path: string | null
}

function text(spec: Record<string, unknown>, key: string): string | null {
  const value = spec[key]
  return typeof value === 'string' && value.trim() ? value : null
}

const CHAT_PAGE = /^\/agent\/c\/\d+$/

/** Only a page of the agent's own settings, or one chat on the Agent page, is linked: the
 * card never leaves this app. */
function isAgentPage(path: string): boolean {
  return (
    CHAT_PAGE.test(path) ||
    /^\/agent(?:\/config\/[a-z-]+|\?(?:bot=\d+&)?settings=(?:details|tools|connectors|skills|commands))$/.test(
      path
    )
  )
}

/**
 * A bot's own page opens its panel over the chat on screen, so the chat stays;
 * anywhere else the card goes to the page's own address.
 */
function useTarget(path: string): To {
  const location = useLocation()
  const settings = new URLSearchParams(path.split('?')[1] ?? '').get('settings')
  if (!settings || !location.pathname.startsWith('/agent')) return path
  const search = new URLSearchParams(location.search)
  search.set('settings', settings)
  return { pathname: location.pathname, search: `?${search}` }
}

/** The page a card's button opens: null when the server knows none (an empty path),
 * undefined for a path that is not an agent page. */
function cardPath(value: unknown): string | null | undefined {
  if (value === '') return null
  return typeof value === 'string' && isAgentPage(value) ? value : undefined
}

function cardOf(spec: Record<string, unknown>): Card | null {
  const ability = text(spec, 'ability')
  const name = text(spec, 'name')
  const where = text(spec, 'where')
  const path = cardPath(spec.path)
  if (!ability || !name || !where || path === undefined) return null
  return { ability, name, where, path }
}

/**
 * A switch of the trader's keeps what they asked for off. The card names the
 * switch and where it is, and its button opens that page; it changes nothing
 * itself, and every order still waits for the trader once the switch is on.
 */
export function SettingOffCard({
  spec,
  className,
}: {
  spec: Record<string, unknown>
  className?: string
}) {
  const card = cardOf(spec)
  const target = useTarget(card?.path ?? '')
  const { pathname } = useLocation()
  if (!card) return null
  const chat = card.path !== null && CHAT_PAGE.test(card.path)
  const button = card.path !== null && card.path !== pathname
  return (
    <div
      className={cn(
        'flex max-w-md flex-col gap-3 rounded-lg border border-border bg-card px-4 py-3',
        className
      )}
      data-testid="setting-off-card"
    >
      <div className="flex items-start gap-2.5">
        <ToggleLeft className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        <p className="text-sm">
          {card.ability} is off. Turn on <span className="font-medium">{card.name}</span> in{' '}
          {card.where}.
        </p>
      </div>
      {button ? (
        <Button asChild size="sm" variant="outline" className="self-start">
          <Link to={target}>
            Open {card.where}
            {chat ? ' on the Agent page' : ''}
          </Link>
        </Button>
      ) : null}
    </div>
  )
}

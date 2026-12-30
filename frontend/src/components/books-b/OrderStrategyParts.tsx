import { Unknown } from '@/components/books-a/StrategyParts'
import { Badge } from '@/components/ui/badge'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { compareHolders, MANUAL } from '@/lib/positionStrategies'
import { cn } from '@/lib/utils'
import { FilterChip } from './BookParts'
import { FILTER_GROUP_LABEL, RULE } from './bookStyles'
import { nameOf, type Senders } from './useOrderStrategies'

/*
 * What the Order Book and the Trade Book show of the strategy behind an order.
 */

const WHY_MANUAL =
  "Manual is an order OpenAlgo has no record of sending: from the broker's own app, from a GTT the broker triggered or, at a few brokers, from Close All in Live."
const NOT_MATCHED =
  "Your broker lists its trades under the exchange's order number, so OpenAlgo cannot tell which strategy a trade is from. The Order Book shows it."

/** The strategy or page that sent an order. */
export function SenderTag({
  sender,
  senders,
}: {
  /** Null while it is not known. */
  sender: string | null
  senders: Senders
}) {
  if (sender === null) {
    const { state, matched } = senders
    if (!matched) return <Unknown why={NOT_MATCHED} />
    if (state === 'failed') return <Unknown why="The strategy could not be read" />
    return (
      <>
        <Skeleton aria-hidden="true" className="h-4 w-20" />
        <span className="sr-only">Reading the strategy</span>
      </>
    )
  }
  return (
    <Badge
      variant="secondary"
      className="max-w-28 max-md:max-w-[75%] 2xl:max-w-36"
      title={sender === MANUAL ? WHY_MANUAL : nameOf(sender, senders)}
    >
      <span className="truncate">{nameOf(sender, senders)}</span>
    </Badge>
  )
}

/** The Strategy group of the Filters dialog: whoever sent an order in the book, and those chosen. */
export function StrategyFilter({
  senders,
  chosen,
  onToggle,
}: {
  senders: Senders
  chosen: string[]
  onToggle: (sender: string) => void
}) {
  const { matched, byOrder } = senders
  const kindAndName = (sender: string) =>
    sender.slice(0, sender.indexOf(':') + 1) + nameOf(sender, senders)
  const choices = [...new Set([...byOrder.values(), ...chosen])].sort((a, b) =>
    compareHolders(a === MANUAL ? a : kindAndName(a), b === MANUAL ? b : kindAndName(b))
  )
  return (
    <div className="space-y-2">
      <Label className={FILTER_GROUP_LABEL}>Strategy</Label>
      {/* The inset keeps a chip's focus outline inside the scrolling box. */}
      <div className="-m-1 flex max-h-36 flex-wrap gap-2 overflow-y-auto p-1">
        {choices.map((sender) => (
          <FilterChip
            key={sender}
            label={nameOf(sender, senders)}
            title={nameOf(sender, senders)}
            active={chosen.includes(sender)}
            onToggle={() => onToggle(sender)}
          />
        ))}
      </div>
      {!matched && <p className="text-text-2 text-xs leading-4">{NOT_MATCHED}</p>}
      {matched && choices.length === 0 && (
        <p className="text-text-2 text-xs leading-4">Nothing to choose from yet.</p>
      )}
      {choices.includes(MANUAL) && (
        <p className="text-text-2 pt-1 text-xs leading-4">{WHY_MANUAL}</p>
      )}
    </div>
  )
}

/** Says that the rows below stand without their strategies, and why a filter does nothing. */
export function StrategiesNotRead({
  what,
  senders: { state, matched },
  filtered,
}: {
  what: 'orders' | 'trades'
  senders: Senders
  filtered: boolean
}) {
  const failed = state === 'failed'
  if (matched ? !failed && (state === 'ready' || !filtered) : !filtered) return null
  return (
    <output
      className={cn(
        'bg-surface text-text-2 block border-b border-line px-3 py-2 text-sm leading-5 xl:px-4',
        RULE
      )}
    >
      {matched ? (
        <>
          {failed
            ? `The strategies behind these ${what} could not be read. Press Refresh to try again.`
            : `Reading the strategies behind these ${what}.`}
          {filtered &&
            ` Until then ${what} of every strategy may be shown, not only of those you chose.`}
        </>
      ) : (
        `${NOT_MATCHED} The strategy filter hides nothing here.`
      )}
    </output>
  )
}

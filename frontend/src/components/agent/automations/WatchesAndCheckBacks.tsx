import { Clock, Eye } from 'lucide-react'
import type { ReactNode } from 'react'
import type { CheckBack, RoutineBotRef, RoutineScope, Watch } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import {
  type UseActiveResult,
  useActiveCheckBacks,
  useActiveWatches,
} from '@/lib/agent/automationSwitches'
import { istTime } from '@/lib/agent/istTime'
import { priceText, watchCondition } from '@/lib/agent/watches'

interface WatchesAndCheckBacksProps {
  bot: RoutineScope
  /** The name a bot goes by here, for a row of every bot's list. */
  nameOf: (bot: RoutineBotRef) => string
  onOpenChat: (conversationId: number) => void
}

function whatIsWatched(watch: Watch): string {
  return watch.orderid === null ? watchCondition(watch) : `order ${watch.orderid} (${watch.symbol})`
}

function watchLine(watch: Watch): string {
  const seen = watch.last_price === null ? '' : `, last ${priceText(watch.last_price)}`
  return watch.status === 'paused'
    ? `Paused: not checked. Still ends at ${istTime(watch.expires_at)}`
    : `Watching${seen}, until ${istTime(watch.expires_at)}`
}

function checkBackLine(item: CheckBack): string {
  return item.status === 'paused'
    ? `Paused: does not start, even once due at ${istTime(item.due_at)}`
    : `Comes back at ${istTime(item.due_at)}`
}

const botRef = (botId: number | null): RoutineBotRef => botId ?? 'builtin'

/**
 * The price watches and check-backs a bot's chats still wait on, each with an
 * on/off switch and cancel, so one can be paused without asking the bot.
 */
export function WatchesAndCheckBacks({ bot, nameOf, onOpenChat }: WatchesAndCheckBacksProps) {
  const watches = useActiveWatches(bot)
  const checkBacks = useActiveCheckBacks(bot)
  const named = (botId: number | null) => (bot === 'all' ? `${nameOf(botRef(botId))}: ` : '')
  const error = watches.error ?? checkBacks.error
  if (watches.items.length === 0 && checkBacks.items.length === 0 && !error) return null
  return (
    // A panel under the list: a 40 band naming it, rows on hairlines.
    <section className="mt-6 border-t border-line [--tw-border-style:var(--rule-style)]">
      <h2 className="flex min-h-10 items-center border-b border-line px-3 text-sm font-semibold text-foreground [--tw-border-style:var(--rule-style)] xl:px-4">
        Watches and check-backs
      </h2>
      <ul
        aria-label="Watches and check-backs"
        // The rule style is set on each row too: the dividers are the rows' own
        // borders, and --tw-border-style does not inherit.
        className="divide-y divide-line border-b border-line [--tw-border-style:var(--rule-style)] *:[--tw-border-style:var(--rule-style)]"
      >
        {watches.items.map((watch) => (
          <Row
            key={`watch-${watch.id}`}
            icon={<Eye className="size-4" aria-hidden />}
            title={`${named(watch.bot_id)}${whatIsWatched(watch)}`}
            note={watch.note}
            line={watchLine(watch)}
            item={watch}
            active={watch.status === 'watching'}
            hooks={watches}
            switchLabel={`Watch ${whatIsWatched(watch)}`}
            cancelLabel={`Stop watching: ${watch.note}`}
            cancelWord="Stop"
            onOpenChat={onOpenChat}
          />
        ))}
        {checkBacks.items.map((item) => (
          <Row
            key={`check-back-${item.id}`}
            icon={<Clock className="size-4" aria-hidden />}
            title={`${named(item.bot_id)}Check-back`}
            note={item.note}
            line={checkBackLine(item)}
            item={item}
            active={item.status === 'pending'}
            hooks={checkBacks}
            switchLabel={`Check back at ${istTime(item.due_at)}`}
            cancelLabel={`Cancel the check-back: ${item.note}`}
            cancelWord="Cancel"
            onOpenChat={onOpenChat}
          />
        ))}
      </ul>
      {error ? (
        <p role="alert" className="px-3 py-2 text-sm text-loss xl:px-4">
          {`${error}. Try again.`}
        </p>
      ) : null}
    </section>
  )
}

interface RowProps<T extends Watch | CheckBack> {
  icon: ReactNode
  title: string
  note: string
  line: string
  item: T
  active: boolean
  hooks: UseActiveResult<T>
  switchLabel: string
  cancelLabel: string
  cancelWord: string
  onOpenChat: (conversationId: number) => void
}

function Row<T extends Watch | CheckBack>({
  icon,
  title,
  note,
  line,
  item,
  active,
  hooks,
  switchLabel,
  cancelLabel,
  cancelWord,
  onOpenChat,
}: RowProps<T>) {
  const busy = hooks.busy(item)
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-3 sm:flex-nowrap xl:px-4">
      <span className="shrink-0 text-text-3 max-sm:mt-0.5 max-sm:self-start">{icon}</span>
      {/* Below 640 the words take the first line whole, as the board has it, and
          Open chat, the switch and Stop or Cancel drop to a second line. The
          title carries a symbol and a price, so it wraps rather than ending in
          an ellipsis. */}
      <div className="min-w-0 flex-1 max-sm:basis-[calc(100%-1.75rem)]">
        <p className="text-sm font-medium [overflow-wrap:anywhere] text-foreground">{title}</p>
        <p className="line-clamp-2 break-words text-sm text-foreground">{note}</p>
        <p className="text-xs text-text-2">{line}</p>
      </div>
      <Button
        type="button"
        size="sm"
        variant="link"
        className="h-auto shrink-0 p-0 text-xs max-sm:ml-7 pointer-coarse:py-2"
        onClick={() => onOpenChat(item.conversation_id)}
      >
        Open chat
      </Button>
      <Switch
        className="max-sm:ml-auto"
        aria-label={switchLabel}
        checked={active}
        disabled={busy}
        onCheckedChange={(on) => hooks.setPaused(item, !on)}
      />
      <Button
        type="button"
        size="sm"
        // Stopping a watch or cancelling a check-back ends it: danger-outline (decision 18).
        variant="danger-outline"
        className="shrink-0 max-md:h-11 md:pointer-coarse:h-9"
        disabled={busy}
        aria-label={cancelLabel}
        onClick={() => hooks.cancel(item)}
      >
        {cancelWord}
      </Button>
    </li>
  )
}

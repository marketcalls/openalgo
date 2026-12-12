import { useMemo, useState } from 'react'
import { LiveQuotesCard } from '../LiveQuotesCard'
import { Unreadable } from '../live'
import { asText } from '../spec'
import { FundsCard, HoldingsCard, OrderBookCard, PositionsCard } from './AccountCards'
import { DepthCard } from './DepthCard'
import { liveQuotesSpec } from './goLive'
import type { SnapshotCardBodyProps } from './parts'
import { QuoteCard } from './QuoteCard'
import { readSnapshot } from './snapshotSpec'
import { WatchlistCard } from './WatchlistCard'

export interface SnapshotCardProps {
  /**
   * The `spec` of a `kind: "snapshot"` frame (`SnapshotSpec`), unvalidated.
   * Pass the frame's own object: its identity keeps the parse from being
   * rebuilt on every streamed token.
   */
  spec: unknown
  /** The frame's `title`. */
  title?: string
  /** The frame's `source`, the provenance label shown under the card. */
  source?: string
  /** Extra classes on the card. */
  className?: string
}

/**
 * Draw one snapshot frame: the card for its read, drawn from the numbers the
 * read returned. A quote, watchlist or depth card offers Go live, which swaps
 * it in place for the realtime card on the same instruments; the swap lives in
 * this component, so a reload shows the snapshot again.
 *
 * @param spec - The frame's `spec`.
 * @param title - The frame's `title`.
 * @param source - The frame's `source`.
 * @param className - Extra classes on the card.
 */
export function SnapshotCard({ spec, title, source, className }: SnapshotCardProps) {
  const snapshot = useMemo(() => readSnapshot(spec), [spec])
  const live = useMemo(() => (snapshot ? liveQuotesSpec(snapshot) : null), [snapshot])
  const [streaming, setStreaming] = useState(false)

  if (!snapshot) return <Unreadable label={asText(title) ?? 'Snapshot'} what="snapshot card" />
  if (streaming && live) {
    return <LiveQuotesCard spec={live} title={title} source={source} className={className} />
  }

  const props: SnapshotCardBodyProps = {
    snapshot,
    title: asText(title) ?? undefined,
    source: asText(source) ?? undefined,
    className,
    onGoLive: live ? () => setStreaming(true) : undefined,
  }
  switch (snapshot.read) {
    case 'quotes':
      return <QuoteCard {...props} />
    case 'multi_quotes':
      return <WatchlistCard {...props} />
    case 'depth':
      return <DepthCard {...props} />
    case 'funds':
      return <FundsCard {...props} />
    case 'positions':
      return <PositionsCard {...props} />
    case 'holdings':
      return <HoldingsCard {...props} />
    case 'order_book':
      return <OrderBookCard {...props} />
  }
}

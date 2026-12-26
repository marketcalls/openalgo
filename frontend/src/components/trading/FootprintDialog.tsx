import { useQuery } from '@tanstack/react-query'
import { useId } from 'react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import type { TradingTerminal } from '@/lib/trading/terminal'

type Snapshot = NonNullable<Awaited<ReturnType<TradingTerminal['footprintSnapshot']>>>
const volume = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 4 })

function showNewestColumn(node: HTMLDivElement | null) {
  if (node) node.scrollLeft = node.scrollWidth
}

function FootprintGrid({ data }: { data: Snapshot }) {
  const { columns, levels, step, peak, labels } = data
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-text-2">
        <span>
          Estimated <span className="text-loss">sell</span> ×{' '}
          <span className="text-profit">buy</span> · Δ = buy − sell
        </span>
        <span>
          Row size {step.toFixed(data.decimals)} · {data.zone}
        </span>
      </div>
      <div ref={showNewestColumn} className="min-h-52 overflow-auto rounded-lg border border-line">
        <table
          className="w-full text-center text-xs tabular-nums"
          aria-label="Estimated volume at price"
        >
          <thead className="sticky top-0 z-10 bg-overlay">
            <tr>
              <th scope="col" className="sticky left-0 bg-overlay p-2 text-left">
                Price from
              </th>
              {columns.map(({ time }, i) => (
                <th key={time} scope="col" className="min-w-28 p-2">
                  <div className="text-[10px] font-normal text-text-2">{labels[i].date}</div>
                  {labels[i].time}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {levels
              .map((price, index) => (
                <tr key={price} className="border-t border-line">
                  <th
                    scope="row"
                    className="sticky left-0 z-[1] whitespace-nowrap bg-overlay px-3 py-2 text-left font-mono font-medium"
                  >
                    {price.toFixed(data.decimals)}
                  </th>
                  {columns.map(({ time, cells }) => {
                    const cell = cells.get(index)
                    if (!cell)
                      return (
                        <td className="text-text-2" key={time}>
                          —
                        </td>
                      )
                    const { sell, buy } = cell
                    const total = sell + buy
                    const dominant = Math.max(sell, buy) >= 3 * Math.min(sell, buy)
                    return (
                      <td key={time} className="border-l border-line px-1 py-0.5">
                        <div className="relative isolate overflow-hidden rounded px-1 py-0.5">
                          <div
                            aria-hidden
                            className="absolute inset-y-0 left-0 -z-10 bg-brand/15"
                            style={{ width: `${(100 * total) / peak}%` }}
                          />
                          <div className="whitespace-nowrap font-mono">
                            <span className="text-loss">{volume.format(sell)}</span> ×{' '}
                            <span className="text-profit">{volume.format(buy)}</span>
                          </div>
                          <div className="text-[10px] text-text-2">
                            {volume.format(total)} vol
                            {dominant && (buy > sell ? ' · Buy ↑' : ' · Sell ↓')}
                          </div>
                        </div>
                      </td>
                    )
                  })}
                </tr>
              ))
              .reverse()}
          </tbody>
          <tfoot className="sticky bottom-0 z-10 bg-overlay font-semibold">
            <tr>
              <th scope="row" className="sticky left-0 bg-overlay p-2 text-left">
                Volume
              </th>
              {columns.map((c) => (
                <td key={c.time}>{c.samples ? volume.format(c.buy + c.sell) : '—'}</td>
              ))}
            </tr>
            <tr>
              <th scope="row" className="sticky left-0 bg-overlay px-2 pb-2 text-left">
                Δ
              </th>
              {columns.map((c) => (
                <td
                  className={
                    c.buy > c.sell ? 'pb-2 text-profit' : c.sell > c.buy ? 'pb-2 text-loss' : 'pb-2'
                  }
                  key={c.time}
                >
                  {c.samples ? volume.format(c.buy - c.sell) : '—'}
                </td>
              ))}
            </tr>
          </tfoot>
        </table>
      </div>
      <p className="text-xs text-text-2">
        Shading shows volume relative to the busiest cell. Arrows flag an estimated imbalance of at
        least 3 to 1. Each source candle spreads volume evenly across its price range. Its close
        within that range estimates the buy share. Flat candles split evenly.
      </p>
    </>
  )
}

interface Props {
  terminal: Pick<TradingTerminal, 'footprintSnapshot'>
  symbol: string
  interval: string
  container: HTMLElement | null
  onClose: () => void
}

export default function FootprintDialog({ terminal, symbol, interval, container, onClose }: Props) {
  const instance = useId()
  const { data, isFetching, isError, refetch } = useQuery({
    queryKey: ['approximate-footprint', instance, symbol, interval],
    queryFn: ({ signal }) => terminal.footprintSnapshot(signal),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent
        container={container}
        className="flex max-h-[90dvh] flex-col gap-3 overflow-y-auto sm:max-w-4xl"
      >
        <DialogHeader>
          <DialogTitle>Approximate Footprint</DialogTitle>
          <DialogDescription>
            {symbol} · {interval} snapshot{' '}
            {data && `· Based on ${data.source === '1s' ? '1-second' : '5-second'} OHLCV data`}
          </DialogDescription>
        </DialogHeader>
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-text-2">
            Estimates only. Tick-level trades and actual bid/ask volumes are unavailable here.
            Recent bars may be incomplete.
          </p>
          <Button size="sm" variant="outline" disabled={isFetching} onClick={() => void refetch()}>
            Refresh
          </Button>
        </div>
        {data && !isError ? (
          <FootprintGrid data={data} />
        ) : (
          <output className="py-8 text-center text-sm">
            {isFetching
              ? 'Loading intraday volume…'
              : !isError
                ? 'No usable second-level volume for these bars.'
                : 'Could not load second-level history. Try refreshing.'}
          </output>
        )}
      </DialogContent>
    </Dialog>
  )
}

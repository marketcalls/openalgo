// pages/strategy/List.tsx
// Saved strategies: status, mode and P&L at a glance.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Inbox } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import {
  deleteStrategy,
  listStrategies,
  type StrategyPnl,
  strategyQueryKeys,
  useStrategyListPnl,
} from '@/api/strategy_module'
import {
  ModeTag,
  Note,
  RowFigure,
  StratBand,
  StratPanel,
} from '@/components/strategy-module/StrategyParts'
import { strategyStatusPill } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import {
  formatIst,
  formatListPnl,
  formatPnl,
  pnlToneClass,
  type StrategySummary,
  universeTabLabel,
} from '@/types/strategy_module'
import { showToast } from '@/utils/toast'

// From 1280 every column has room; below it the tags and the second line fold
// into the Name cell and the table keeps the P&L and the actions.
const WIDE_ONLY = 'max-xl:hidden'

/** A finalised row keeps 0.00 as a measured zero; any other row reads an untraded zero as blank. */
function pnlText(pnl: StrategyPnl | undefined, key: 'realized' | 'unrealized' | 'total'): string {
  return pnl?.finalized ? formatPnl(pnl[key]) : formatListPnl(pnl?.[key])
}

/** The status, mode and type tags a row carries. */
function RowTags({ row }: { row: StrategySummary }) {
  return (
    <>
      <Badge variant={strategyStatusPill(row.status)}>{row.status}</Badge>
      <ModeTag liveEnabled={row.live_enabled} />
      <Badge variant="outline">{row.strategy_type}</Badge>
    </>
  )
}

/** One strategy as a phone list row: name and total, tags, the two legs of P&L, then actions. */
function StrategyPhoneRow({
  row,
  pnl,
  actions,
}: {
  row: StrategySummary
  pnl: StrategyPnl | undefined
  actions: ReactNode
}) {
  return (
    <li className="border-grid flex flex-col gap-2 border-b px-3 py-3">
      <div className="flex items-start justify-between gap-3">
        <Link
          to={`/strategy/${row.id}`}
          className="text-foreground min-w-0 text-sm leading-5 font-medium hover:underline"
        >
          {row.name}
        </Link>
        <span
          className={cn(
            'shrink-0 font-mono text-sm leading-5 font-medium',
            pnlToneClass(pnl?.total)
          )}
        >
          {pnlText(pnl, 'total')}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <RowTags row={row} />
      </div>
      <div className="text-text-3 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-4">
        <RowFigure
          label="Realized"
          value={pnlText(pnl, 'realized')}
          className={pnlToneClass(pnl?.realized)}
        />
        <RowFigure
          label="Unrealized"
          value={pnlText(pnl, 'unrealized')}
          className={pnlToneClass(pnl?.unrealized)}
        />
      </div>
      <p className="text-text-2 text-xs leading-4">
        {universeTabLabel(row.universe_tab)} · <span className="font-mono">{row.underlying}</span> ·
        Updated {formatIst(row.updated_at, false)}
      </p>
      <div className="flex items-center justify-end gap-2">
        {row.status === 'running' ? (
          <span className="text-text-3 mr-auto text-xs">Cannot delete while running</span>
        ) : null}
        {actions}
      </div>
    </li>
  )
}

/**
 * One strategy as a table row. Below 1280 the tags and the second line fold
 * into the Name cell, and the columns they leave are hidden.
 */
function StrategyTableRow({
  row,
  pnl,
  actions,
}: {
  row: StrategySummary
  pnl: StrategyPnl | undefined
  actions: ReactNode
}) {
  return (
    <TableRow>
      <TableCell className="py-1.5 max-xl:py-3">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Link
            to={`/strategy/${row.id}`}
            className="text-foreground text-sm leading-5 font-medium hover:underline"
          >
            {row.name}
          </Link>
          <span className="flex items-center gap-1.5 xl:hidden">
            <RowTags row={row} />
          </span>
        </div>
        <div className="text-text-2 text-xs leading-4">
          {universeTabLabel(row.universe_tab)}
          <span className="xl:hidden">
            {' '}
            · <span className="font-mono">{row.underlying}</span> · Updated{' '}
            {formatIst(row.updated_at, false)}
          </span>
        </div>
      </TableCell>
      <TableCell className={WIDE_ONLY}>
        <Badge variant={strategyStatusPill(row.status)}>{row.status}</Badge>
      </TableCell>
      <TableCell className={WIDE_ONLY}>
        <ModeTag liveEnabled={row.live_enabled} />
      </TableCell>
      <TableCell className={cn('font-mono text-xs', WIDE_ONLY)}>{row.underlying}</TableCell>
      <TableCell className={WIDE_ONLY}>
        <Badge variant="outline">{row.strategy_type}</Badge>
      </TableCell>
      <TableCell className={cn('text-right font-mono text-xs', pnlToneClass(pnl?.realized))}>
        {pnlText(pnl, 'realized')}
      </TableCell>
      <TableCell className={cn('text-right font-mono text-xs', pnlToneClass(pnl?.unrealized))}>
        {pnlText(pnl, 'unrealized')}
      </TableCell>
      <TableCell className={cn('text-right font-mono font-medium', pnlToneClass(pnl?.total))}>
        {pnlText(pnl, 'total')}
      </TableCell>
      <TableCell className={cn('text-text-2 font-mono text-xs', WIDE_ONLY)}>
        {formatIst(row.updated_at, false)}
      </TableCell>
      <TableCell className="text-right">
        <div className="flex items-center justify-end gap-2">{actions}</div>
        {row.status === 'running' ? (
          <p className="text-text-3 pt-1 text-xs xl:hidden">Cannot delete while running</p>
        ) : null}
      </TableCell>
    </TableRow>
  )
}

export default function StrategyList() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // Below 768 the table becomes one list row per strategy, so the P&L and the
  // actions are on screen without a sideways scroll.
  const phone = useMediaQuery(PHONE_QUERY)
  const [deleteTargetId, setDeleteTargetId] = useState<number | null>(null)

  const { data, isLoading, error } = useQuery({
    queryKey: strategyQueryKeys.list({}),
    queryFn: () => listStrategies({}),
    refetchInterval: 30_000,
  })

  const rows = data ?? []
  const pnlById = useStrategyListPnl(rows)

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteStrategy(id),
    onSuccess: () => {
      showToast.success('Strategy deleted')
      queryClient.invalidateQueries({ queryKey: strategyQueryKeys.strategies() })
      setDeleteTargetId(null)
    },
    onError: (err: Error) => {
      showToast.error(err.message || 'Delete failed')
    },
  })

  const rowActions = (row: StrategySummary, className?: string) => (
    <>
      <Button
        size={phone ? 'touch' : 'xs'}
        variant="outline"
        className={className}
        onClick={() => navigate(`/strategy/${row.id}`)}
      >
        Open
      </Button>
      <Button
        size={phone ? 'touch' : 'xs'}
        variant="danger-outline"
        className={className}
        disabled={row.status === 'running'}
        title={row.status === 'running' ? `Cannot delete while ${row.status}` : undefined}
        onClick={() => setDeleteTargetId(row.id)}
      >
        Delete
      </Button>
    </>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <StratBand
        title="Strategies"
        description="Multi-leg options strategies with end-to-end risk management. Sandbox by default; live mode requires explicit per-strategy opt-in."
        actions={
          <Button size={phone ? 'touch' : 'default'} onClick={() => navigate('/strategy/new')}>
            + New strategy
          </Button>
        }
      />

      <StratPanel
        title="Saved strategies"
        meta={
          <>
            P&amp;L columns are live for running strategies and reflect the last-run snapshot for
            stopped strategies. Status shows whether a run is currently active.
          </>
        }
        contentClassName="p-0"
      >
        {error ? (
          <div className="p-3 xl:p-4">
            <Note tone="loss" as="p">
              Failed to load strategies. Check the backend logs.
            </Note>
          </div>
        ) : isLoading ? (
          <div className="flex flex-col gap-2 p-3 xl:p-4">
            <Skeleton className="h-8" />
            <Skeleton className="h-8" />
            <Skeleton className="h-8" />
            <p className="text-text-3 pt-2 text-xs">Loading…</p>
          </div>
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center gap-3 px-6 py-8 text-center">
            <Inbox aria-hidden="true" className="text-text-3 size-6" />
            <p className="text-foreground text-sm font-medium">No strategies yet.</p>
            <Button
              variant="secondary"
              size={phone ? 'touch' : 'sm'}
              onClick={() => navigate('/strategy/new')}
            >
              Create your first strategy
            </Button>
          </div>
        ) : phone ? (
          <ul>
            {rows.map((row) => (
              <StrategyPhoneRow
                key={row.id}
                row={row}
                pnl={pnlById.get(row.id)}
                actions={rowActions(row)}
              />
            ))}
          </ul>
        ) : (
          <Table className="[&_tbody_td]:h-9">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead className={WIDE_ONLY}>Status</TableHead>
                <TableHead className={WIDE_ONLY}>Mode</TableHead>
                <TableHead className={WIDE_ONLY}>Underlying</TableHead>
                <TableHead className={WIDE_ONLY}>Type</TableHead>
                <TableHead className="text-right">Realized</TableHead>
                <TableHead className="text-right">Unrealized</TableHead>
                <TableHead className="text-right">Total P&amp;L</TableHead>
                <TableHead className={WIDE_ONLY}>Updated</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <StrategyTableRow
                  key={row.id}
                  row={row}
                  pnl={pnlById.get(row.id)}
                  actions={rowActions(row, 'max-xl:h-9 max-xl:px-[15px] max-xl:text-sm')}
                />
              ))}
            </TableBody>
          </Table>
        )}
      </StratPanel>

      <Dialog
        open={deleteTargetId !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTargetId(null)
        }}
      >
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle>Delete this strategy?</DialogTitle>
            <DialogDescription>
              This permanently removes the strategy and its audit trail. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              size={phone ? 'touch' : 'default'}
              onClick={() => setDeleteTargetId(null)}
              disabled={deleteMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              size={phone ? 'touch' : 'default'}
              className="min-w-[120px]"
              disabled={deleteMutation.isPending}
              onClick={() => {
                if (deleteTargetId !== null) deleteMutation.mutate(deleteTargetId)
              }}
            >
              {deleteMutation.isPending ? 'Working…' : 'Delete'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

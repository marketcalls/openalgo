// pages/strategy/Edit.tsx
// Loads a strategy, then hands it to the wizard to edit in place.

import { useQuery } from '@tanstack/react-query'
import { CircleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router'
import { getStrategy, strategyQueryKeys } from '@/api/strategy_module'
import { RULE } from '@/components/strategy-module/strategyLook'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { cn } from '@/lib/utils'
import StrategyWizard from './Wizard'

/** A page state on the surface band, centred, before the form can be shown. */
function EditState({ children }: { children: ReactNode }) {
  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <div
        className={cn(
          'bg-surface flex flex-col items-center gap-3 border-b border-line px-6 py-10 text-center',
          RULE
        )}
      >
        {children}
      </div>
    </div>
  )
}

export default function StrategyEdit() {
  // Named to match the route, which declares :strategyId. Destructuring
  // `id` from it yields undefined, so every visit to /strategy/<n> failed
  // its own validity check and rendered "Invalid strategy id".
  const { strategyId } = useParams<{ strategyId: string }>()
  const navigate = useNavigate()
  const numId = Number(strategyId)

  const {
    data: strategy,
    isLoading,
    error,
  } = useQuery({
    queryKey: strategyQueryKeys.strategy(numId),
    queryFn: () => getStrategy(numId),
    enabled: Number.isFinite(numId) && numId > 0,
  })

  if (isLoading) {
    return (
      <EditState>
        <div className="text-text-2 flex items-center gap-2 text-sm">
          <Spinner />
          Loading strategy…
        </div>
      </EditState>
    )
  }

  if (error || !strategy) {
    return (
      <EditState>
        <CircleAlert aria-hidden="true" className="text-loss size-6" />
        <p className="text-foreground text-sm font-medium">Failed to load strategy.</p>
        <Button
          variant="outline"
          className="max-md:h-11 max-md:w-full"
          onClick={() => navigate('/strategy')}
        >
          Back to list
        </Button>
      </EditState>
    )
  }

  // The server answers a PATCH on a running strategy with a 409. Saying so here
  // is a clearer explanation than letting the user fill in a form and then be
  // told the whole thing was refused.
  if (strategy.status === 'running') {
    return (
      <EditState>
        <p className="text-foreground text-sm">
          This strategy is currently <span className="font-mono">{strategy.status}</span>. Stop it
          before editing.
        </p>
        <Button
          variant="outline"
          className="max-md:h-11 max-md:w-full"
          onClick={() => navigate(`/strategy/${strategy.id}`)}
        >
          Back to detail
        </Button>
      </EditState>
    )
  }

  return <StrategyWizard editing={strategy} />
}

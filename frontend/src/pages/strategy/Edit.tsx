// pages/strategy/Edit.tsx
// Loads a strategy, then hands it to the wizard to edit in place.

import { useQuery } from '@tanstack/react-query'
import { CircleAlert } from 'lucide-react'
import { useNavigate, useParams } from 'react-router'
import { getStrategy, strategyQueryKeys } from '@/api/strategy_module'
import { PageState } from '@/components/strategy-module/StrategyParts'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import StrategyWizard from './Wizard'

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
      <PageState>
        <div className="text-text-2 flex items-center gap-2 text-sm">
          <Spinner />
          Loading strategy…
        </div>
      </PageState>
    )
  }

  if (error || !strategy) {
    return (
      <PageState>
        <CircleAlert aria-hidden="true" className="text-loss size-6" />
        <p className="text-foreground text-sm font-medium">Failed to load strategy.</p>
        <Button
          variant="outline"
          className="max-md:h-11 max-md:w-full"
          onClick={() => navigate('/strategy')}
        >
          Back to list
        </Button>
      </PageState>
    )
  }

  // The server answers a PATCH on a running strategy with a 409. Saying so here
  // is a clearer explanation than letting the user fill in a form and then be
  // told the whole thing was refused.
  if (strategy.status === 'running') {
    return (
      <PageState>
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
      </PageState>
    )
  }

  return <StrategyWizard editing={strategy} />
}

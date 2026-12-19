import { Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { type Direction, STRATEGY_TEMPLATES, type StrategyTemplate } from '@/lib/strategyTemplates'
import { cn } from '@/lib/utils'

export interface TemplateGridProps {
  direction: Direction
  onDirectionChange: (d: Direction) => void
  onPick: (tpl: StrategyTemplate) => void
}

// The word and its count carry the direction, so the filters take no colour.
const DIRECTION_FILTERS: Array<{ value: Direction; label: string }> = [
  { value: 'BULLISH', label: 'Bullish' },
  { value: 'BEARISH', label: 'Bearish' },
  { value: 'NON_DIRECTIONAL', label: 'Neutral' },
]

/** A 40 x 16 glyph of the payoff at expiry over a dashed zero line. */
function MiniPayoffIcon({ path }: { path: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 100 40"
      preserveAspectRatio="none"
      className="h-4 w-10 shrink-0"
      fill="none"
      strokeWidth={3.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <line
        x1="0"
        y1="20"
        x2="100"
        y2="20"
        className="stroke-text-3"
        strokeWidth="2"
        strokeDasharray="4 4"
      />
      <path d={path} className="stroke-text-2" />
    </svg>
  )
}

export function TemplateGrid({ direction, onDirectionChange, onPick }: TemplateGridProps) {
  const [query, setQuery] = useState('')

  const counts = useMemo(() => {
    const c: Record<Direction, number> = { BULLISH: 0, BEARISH: 0, NON_DIRECTIONAL: 0 }
    for (const t of STRATEGY_TEMPLATES) c[t.direction]++
    return c
  }, [])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return STRATEGY_TEMPLATES.filter(
      (t) => t.direction === direction && (!q || t.name.toLowerCase().includes(q))
    )
  }, [direction, query])

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Section heading */}
      <div className="flex h-10 shrink-0 items-center px-4">
        <h3 className="text-sm leading-5 font-semibold text-foreground">Strategy Library</h3>
      </div>
      <div className="shrink-0 space-y-2 px-4 pb-3">
        <p className="text-xs text-text-3">
          {filtered.length} {filtered.length === 1 ? 'template' : 'templates'} · click to configure
        </p>

        {/* Search */}
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
          <Input
            aria-label="Search strategy templates"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search strategy..."
            className="h-11 pl-8 md:h-8"
          />
        </div>

        {/* Direction filters with counts, drawn as one segmented track. */}
        <div className="flex h-11 w-full items-stretch rounded-md bg-raised p-0.5 md:h-7">
          {DIRECTION_FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              onClick={() => onDirectionChange(f.value)}
              aria-pressed={direction === f.value}
              className={cn(
                'inline-flex flex-1 items-center justify-center gap-1 rounded-sm border border-transparent px-1.5 text-xs font-medium whitespace-nowrap text-text-2 transition-colors outline-none hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
                direction === f.value && 'border-line bg-surface text-foreground'
              )}
            >
              {f.label}
              <span className="tabular-nums">{counts[f.value]}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Template list */}
      {filtered.length === 0 ? (
        <div className="flex flex-col items-start gap-1 px-4 py-3">
          <p className="text-sm text-text-2">No strategies match "{query}"</p>
          <Button variant="link" size="sm" onClick={() => setQuery('')} className="px-0">
            Clear search
          </Button>
        </div>
      ) : (
        <ul className="min-h-0 flex-1 overflow-y-auto pb-2">
          {filtered.map((tpl) => (
            <li key={tpl.id}>
              <button
                type="button"
                onClick={() => onPick(tpl)}
                className="flex min-h-11 w-full items-center gap-2.5 px-4 py-1 text-left transition-colors outline-none hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring active:bg-pressed md:min-h-8 md:py-1.5"
              >
                <MiniPayoffIcon path={tpl.payoffPath} />
                {/* A name wraps in a narrow column rather than ending in an ellipsis. */}
                <h4 className="min-w-0 flex-1 text-sm leading-5 font-normal text-foreground [overflow-wrap:anywhere]">
                  {tpl.name}
                </h4>
                {tpl.illustrativePreview && (
                  <span className="shrink-0 rounded-sm bg-warning-soft px-1 text-[11px] leading-4 text-warning">
                    Illustrative
                  </span>
                )}
                <span className="shrink-0 font-mono text-xs text-text-3">
                  {tpl.legs.length} {tpl.legs.length === 1 ? 'leg' : 'legs'}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

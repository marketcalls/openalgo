/**
 * The tile that sits beside a provider name: the provider's first letter on a
 * neutral background.
 *
 * Every provider gets the same theme colours. No logo, brand mark or brand
 * colour is drawn for any vendor, so the tile carries only the letter. It is
 * always rendered next to the provider name in text, so it is `aria-hidden`.
 */

import { cn } from '@/lib/utils'

function monogramFor(id: string): string {
  const letter = id.replace(/[^a-zA-Z0-9]/g, '').slice(0, 1)
  return letter ? letter.toUpperCase() : '?'
}

export interface ProviderIconProps {
  /** A LiteLLM provider id such as `together_ai`, or the catalog icon slug. */
  provider: string
  className?: string
}

export function ProviderIcon({ provider, className }: ProviderIconProps) {
  const key = (provider || '').trim().toLowerCase()

  return (
    <span
      aria-hidden="true"
      data-provider={key}
      className={cn(
        'inline-flex size-8 shrink-0 items-center justify-center rounded-lg border border-border bg-muted text-sm font-semibold text-muted-foreground',
        className
      )}
    >
      {monogramFor(key)}
    </span>
  )
}

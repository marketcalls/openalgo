import type { OpenInterestUnit } from '@/types/option-chain'

/** Open interest in whole lots, from the figure as the exchange publishes it. */
export function openInterestInLots(
  oi: number,
  lotSize: number | undefined,
  unit: OpenInterestUnit | null | undefined
): number {
  return Math.round(unit === 'lots' ? oi : oi / (lotSize || 1))
}

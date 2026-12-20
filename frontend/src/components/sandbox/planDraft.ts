import { isAmount } from '@/lib/sandboxCharges'

/** The brokerage a trader has typed for each segment, saved or not. */
export type Draft = Record<string, { flat: string; percent: string }>

/** Compared as numbers, so 20 and 20.0 are the same plan. */
export function sameAmount(a: string, b: string): boolean {
  return isAmount(a) && isAmount(b) ? Number(a) === Number(b) : a === b
}

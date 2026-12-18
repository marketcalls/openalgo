/**
 * Put open interest (or volume) over call open interest (or volume). With no
 * calls the division has no answer, so the ratio is null: a 0 in its place
 * would read as a book of calls with not one put. Shown with `formatRatio`.
 */
export function putCallRatio(puts: number, calls: number): number | null {
  return calls > 0 ? puts / calls : null
}

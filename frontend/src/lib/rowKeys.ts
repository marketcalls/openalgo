/**
 * Pair each row of a list with a key built from its own id.
 *
 * A row is keyed by its id. When an id repeats (a partial fill reports its
 * order id again), the repeat is keyed by the id and how many times it has
 * appeared so far. Keys therefore stay with their rows when rows are added,
 * removed or re-sorted around them, which a key built from the list position
 * does not: there every row after an insertion is given a new key and
 * remounted, and a focused button inside one loses focus.
 *
 * @param rows - The rows, in the order they are drawn.
 * @param idOf - The row's natural id.
 * @returns Each row with its key, in the same order.
 */
export function keyedRows<T>(
  rows: readonly T[],
  idOf: (row: T) => string
): { key: string; row: T }[] {
  const seen = new Map<string, number>()
  return rows.map((row) => {
    const id = idOf(row)
    const repeat = seen.get(id) ?? 0
    seen.set(id, repeat + 1)
    return { key: repeat === 0 ? id : `${id}#${repeat}`, row }
  })
}

/**
 * The keys of `keyedRows`, looked up by row, for a list whose keys are worked
 * out once in a memo and read where each row is drawn.
 *
 * @param rows - The rows, in the order they are drawn.
 * @param idOf - The row's natural id.
 * @returns Each row's key.
 */
export function rowKeyMap<T>(rows: readonly T[], idOf: (row: T) => string): Map<T, string> {
  return new Map(keyedRows(rows, idOf).map(({ key, row }) => [row, key]))
}

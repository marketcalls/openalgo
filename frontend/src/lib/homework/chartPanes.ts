/**
 * Narrow chart contract needed to detect and prune orphan empty sub-panes.
 */
export interface PrunableChart {
  panes?: () => readonly { series: () => readonly unknown[] }[]
  primaryPaneIndex?: () => number
  indicators?: () => readonly { paneIndex: number }[]
  removePane?: (index: number) => boolean
}

/**
 * Remove any non-primary pane that holds neither an active indicator nor any
 * plotted series. Iterates from the bottommost pane upward so earlier indices
 * stay stable as trailing orphan panes are removed.
 */
export function pruneEmptyPanes(chart: PrunableChart | null | undefined): boolean {
  if (!chart?.panes || !chart.primaryPaneIndex || !chart.indicators || !chart.removePane) {
    return false
  }
  const primary = chart.primaryPaneIndex()
  const usedByIndicator = new Set(chart.indicators().map((ind) => ind.paneIndex))
  const panes = chart.panes()
  let removed = false
  for (let i = panes.length - 1; i >= 0; i--) {
    if (i === primary) continue
    if (usedByIndicator.has(i)) continue
    if ((panes[i]?.series().length ?? 0) > 0) continue
    if (chart.removePane(i)) {
      removed = true
    }
  }
  return removed
}

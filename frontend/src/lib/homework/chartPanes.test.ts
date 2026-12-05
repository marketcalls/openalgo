import { describe, expect, it, vi } from 'vitest'
import { pruneEmptyPanes } from './chartPanes'

function makeChart(opts: {
  primary?: number
  panes: number[] // series count per pane
  indicators: number[] // paneIndex for each indicator
}) {
  const panes = opts.panes.map((count) => ({
    series: () => Array.from({ length: count }, (_, idx) => ({ id: idx })),
  }))
  let primary = opts.primary ?? 0
  const indicators = opts.indicators.map((paneIndex) => ({ paneIndex }))
  const removedIndices: number[] = []
  const removePane = vi.fn((index: number) => {
    if (index === primary || index < 0 || index >= panes.length) return false
    panes.splice(index, 1)
    if (primary > index) primary -= 1
    for (const ind of indicators) {
      if (ind.paneIndex > index) ind.paneIndex -= 1
    }
    removedIndices.push(index)
    return true
  })
  return {
    chart: {
      panes: () => panes,
      primaryPaneIndex: () => primary,
      indicators: () => indicators,
      removePane,
    },
    removedIndices,
    getPaneCount: () => panes.length,
    getPrimary: () => primary,
  }
}

describe('pruneEmptyPanes', () => {
  it('never removes the primary pane even when it has zero series', () => {
    const stub = makeChart({ panes: [0], indicators: [] })
    expect(pruneEmptyPanes(stub.chart)).toBe(false)
    expect(stub.removedIndices).toEqual([])
    expect(stub.getPaneCount()).toBe(1)
  })

  it('removes an orphan empty sub-pane while preserving primary pane', () => {
    const stub = makeChart({ panes: [1, 0], indicators: [] })
    expect(pruneEmptyPanes(stub.chart)).toBe(true)
    expect(stub.removedIndices).toEqual([1])
    expect(stub.getPaneCount()).toBe(1)
  })

  it('preserves a sub-pane that hosts an active indicator', () => {
    const stub = makeChart({ panes: [1, 0, 0], indicators: [1] })
    expect(pruneEmptyPanes(stub.chart)).toBe(true)
    expect(stub.removedIndices).toEqual([2])
    expect(stub.getPaneCount()).toBe(2)
  })

  it('preserves a sub-pane that has plotted series without an indicator handle', () => {
    const stub = makeChart({ panes: [1, 2, 0], indicators: [] })
    expect(pruneEmptyPanes(stub.chart)).toBe(true)
    expect(stub.removedIndices).toEqual([2])
    expect(stub.getPaneCount()).toBe(2)
  })

  it('removes empty panes above and below a relocated primary pane', () => {
    const stub = makeChart({ primary: 1, panes: [0, 1, 0], indicators: [] })
    expect(pruneEmptyPanes(stub.chart)).toBe(true)
    expect(stub.removedIndices).toEqual([2, 0])
    expect(stub.getPaneCount()).toBe(1)
    expect(stub.getPrimary()).toBe(0)
  })
})

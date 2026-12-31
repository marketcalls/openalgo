import { type ChartObjects, createLinkGroup } from 'openalgo-charts'
import { parseWorkspacePayload, type WorkspacePayload } from 'openalgo-charts/workspace'
import type { GridWeights } from './gridSizes'
import type { TradingTerminal } from './terminal'
import { workspaceGridGeometry } from './workspaceGrid'

let generation = 0
const isolated = { crosshair: false, viewport: false, symbol: false, interval: false }

/** Created by the workspace transition, never during a React render. */
export class PreparedChartGrid {
  readonly key = `workspace-${++generation}`
  readonly payload: WorkspacePayload
  readonly geometry: ReturnType<typeof workspaceGridGeometry>
  readonly linkGroup
  readonly terminals = new Map<string, TradingTerminal>()
  readonly symbols = new Map<string, string | null>()
  readonly objects = new Map<string, ChartObjects>()
  readonly ready: Promise<void>
  private readonly initializedPanes = new Set<string>()
  private resolve!: () => void
  private reject!: (error: unknown) => void
  private closed = false
  private failure: unknown
  private locked = true
  /** The split the trader dragged to, once they have; until then the document's own. */
  private dragged: GridWeights | null = null

  get disposed(): boolean {
    return this.closed
  }

  constructor(input: WorkspacePayload) {
    this.payload = parseWorkspacePayload(input)
    this.geometry = workspaceGridGeometry(this.payload)
    this.linkGroup = createLinkGroup(isolated)
    this.ready = new Promise<void>((resolve, reject) => {
      this.resolve = resolve
      this.reject = reject
    })
    // Cancellation can happen before the transition starts awaiting this promise.
    void this.ready.catch(() => {})
  }

  register(id: string, terminal: TradingTerminal | null): void {
    if (this.closed) return
    if (!this.payload.panes.some((pane) => pane.id === id))
      throw new Error('Unknown workspace pane')
    this.initializedPanes.delete(id)
    if (terminal) {
      this.terminals.set(id, terminal)
      terminal.setWorkspaceTransitionLocked(this.locked)
      if (this.locked) terminal.setArmed(false)
    } else this.terminals.delete(id)
  }

  initialized(id: string, terminal: TradingTerminal): void {
    if (this.closed || this.failure || this.terminals.get(id) !== terminal) return
    this.initializedPanes.add(id)
    if (this.initializedPanes.size === this.payload.panes.length) this.resolve()
  }

  fail(error: unknown): void {
    if (this.closed) return
    this.failure = error instanceof Error ? error : new Error(String(error))
    this.reject(this.failure)
  }

  activate(sync: WorkspacePayload['sync']): void {
    this.assertReady()
    this.linkGroup.setOptions(sync)
  }

  setLocked(locked: boolean): void {
    if (this.closed) return
    this.locked = locked
    for (const terminal of this.terminals.values()) {
      terminal.setWorkspaceTransitionLocked(locked)
      if (locked) terminal.setArmed(false)
    }
  }

  /** The row and column weights the grid is drawn with. */
  weights(): GridWeights {
    if (this.dragged) return { columns: [...this.dragged.columns], rows: [...this.dragged.rows] }
    const { layout } = this.payload
    return {
      columns: layout.columnWeights ?? Array<number>(layout.columns).fill(1),
      rows: layout.rowWeights ?? Array<number>(layout.rows).fill(1),
    }
  }

  /** Keep a dragged split, so the next save writes it into the document. */
  setWeights(weights: GridWeights): void {
    const { layout } = this.payload
    if (weights.columns.length !== layout.columns || weights.rows.length !== layout.rows)
      throw new Error('The split does not match the grid')
    this.dragged = { columns: [...weights.columns], rows: [...weights.rows] }
  }

  capture(activePaneId: string, sync: WorkspacePayload['sync']): WorkspacePayload {
    this.assertReady()
    return this.document(
      activePaneId,
      sync,
      this.payload.panes.map((pane) => this.terminals.get(pane.id)!.captureWorkspacePane(pane.id))
    )
  }

  /**
   * Every pane captured on its own, for a reader that cannot wait for the
   * whole grid. A pane whose chart refuses (loading, failed history, replay,
   * studies or drawings still arriving) or is not built yet keeps the pane of
   * the document the grid opened with, and its id is listed in `failed`.
   * `drawings: false` captures each chart without its drawings.
   */
  captureEach(
    activePaneId: string,
    sync: WorkspacePayload['sync'],
    options: { drawings?: boolean } = {}
  ): { payload: WorkspacePayload; failed: string[] } {
    if (this.closed) throw new Error('Workspace grid is closed')
    const failed: string[] = []
    const panes = this.payload.panes.map((pane) => {
      const terminal = this.terminals.get(pane.id)
      try {
        if (terminal) return terminal.captureWorkspacePane(pane.id, options)
      } catch {
        // Refused: the document's pane stands in below.
      }
      failed.push(pane.id)
      return pane
    })
    return { payload: this.document(activePaneId, sync, panes), failed }
  }

  /** The grid's document with these panes, the dragged split and the selection. */
  private document(
    activePaneId: string,
    sync: WorkspacePayload['sync'],
    panes: WorkspacePayload['panes']
  ): WorkspacePayload {
    return parseWorkspacePayload({
      ...this.payload,
      ...(this.dragged
        ? {
            layout: {
              ...this.payload.layout,
              columnWeights: this.dragged.columns,
              rowWeights: this.dragged.rows,
            },
          }
        : {}),
      activePaneId,
      sync,
      panes,
    })
  }

  destroy(): void {
    if (this.closed) return
    this.closed = true
    this.reject(new Error('Workspace grid is closed'))
    const terminals = [...this.terminals.values()]
    this.terminals.clear()
    this.symbols.clear()
    this.objects.clear()
    this.initializedPanes.clear()
    const errors: unknown[] = []
    const release = (action: () => void) => {
      try {
        action()
      } catch (error) {
        errors.push(error)
      }
    }
    for (const terminal of terminals) {
      // One host callback must not prevent the other charts from releasing feeds.
      release(() => terminal.setWorkspaceTransitionLocked(true))
      release(() => terminal.setArmed(false))
      release(() => terminal.destroy())
    }
    release(() => this.linkGroup.destroy())
    if (errors.length) throw new AggregateError(errors, 'Workspace cleanup failed')
  }

  private assertReady(): void {
    if (this.closed) throw new Error('Workspace grid is closed')
    if (this.failure) throw this.failure
    if (this.initializedPanes.size !== this.payload.panes.length)
      throw new Error('Every workspace pane must be ready')
  }
}

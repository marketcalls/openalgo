/**
 * The engine, on a thread of its own.
 *
 * **Why this file exists at all.** Folding a hundred thousand bars takes most
 * of a second, and the thread it would take it from is the one drawing a live
 * chart and a live price. On an ordinary page a slow function is a slow button;
 * on a trading terminal it stalls the things somebody is watching while they
 * wait. A run also starts on its own now when the instrument or the interval
 * changes, so the pause arrives without anybody pressing anything.
 *
 * **It is a worker and not a chunked loop for one reason: the engine is a
 * single call.** `backtest` walks every bar and folds the report before it
 * returns, with no yield point to hand back at, so nothing short of another
 * thread keeps the terminal drawing through it.
 *
 * **The engine is a pure function over data, which is what makes this safe.** It
 * reads bars and a compiled program and answers a record; it holds no state
 * between calls, touches nothing outside itself and has no dependency of its
 * own. So running it here rather than on the page cannot change an answer. That
 * is the same property the second engine in the Python host rests on, and it is
 * why this is a move rather than a reimplementation.
 *
 * **Everything crossing the boundary is plain data.** A compiled program is
 * JSON, bars are numbers, settings are values, and the report that comes back
 * is the same. Nothing here is a function, a class or a handle, so the
 * structured clone the browser does on the way across is total rather than
 * lossy. It is also a copy, which costs: at a hundred thousand bars the arrays
 * are a few megabytes each way. Measured against a second of frozen chart, the
 * copy is the cheaper of the two.
 *
 * **Built as a served file, deliberately.** This application's content security
 * policy allows scripts from its own origin and nothing else, so a worker built
 * from a blob URL or a data URL is refused by the browser. `new URL(...,
 * import.meta.url)` is the form the bundler recognises: it emits a real file
 * beside the rest of the build and the page loads it from its own origin.
 */

import type {
  BacktestMessage,
  BacktestPoolInitMessage,
  BacktestPoolRunMessage,
  BacktestPoolRunReply,
  BacktestReply,
  BacktestWorkerOutgoing,
} from './backtestWorkerProtocol'

/** How long a run may take before the page stops waiting for it. */
const PATIENCE_MS = 60_000

/**
 * Whether this environment can run one.
 *
 * Checked rather than assumed: the test environment has no `Worker`, and a
 * browser may have it behind a setting. A caller that cannot have one falls
 * back to running the engine inline, which is slower for the page and answers
 * exactly the same thing.
 */
export function workersAvailable(): boolean {
  return typeof Worker !== 'undefined' && typeof URL !== 'undefined'
}

/**
 * One run, on a worker, resolved with whatever the engine answered.
 *
 * **A worker per run, not one kept alive.** A run is rare, it is started again
 * whenever the instrument or the interval changes, and the previous one is
 * abandoned when it does. A pool would have to decide what to do with a run
 * nobody wants any more; terminating the worker is that decision, made once and
 * unambiguously, and it is the only way to actually stop an engine call that is
 * already walking bars. Starting one costs a few milliseconds against a run
 * measured in hundreds.
 *
 * Rejects rather than resolving on a failure, so a caller can tell "the engine
 * refused this run", which is an answer, from "the run never happened", which
 * is not. The caller's own fallback is what turns the second into a run on the
 * page instead.
 */
export function runOnWorker(
  message: BacktestMessage,
  signal?: AbortSignal
): Promise<BacktestReply> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new Error('aborted'))
      return
    }

    let worker: Worker
    try {
      worker = new Worker(new URL('./backtestWorkerEntry.ts', import.meta.url), {
        type: 'module',
      })
    } catch (refused) {
      // A policy that will not load it, or an environment without them. The
      // caller runs the engine inline instead, which is the whole reason this
      // reports the failure rather than swallowing it.
      reject(refused instanceof Error ? refused : new Error('the worker could not be started'))
      return
    }

    let settled = false

    // One place that tears down, so no path can leave a worker running. A
    // worker the page has stopped listening to still holds a thread and the
    // few megabytes of bars that were copied into it.
    const finish = (act: () => void) => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      worker.terminate()
      act()
    }

    const onAbort = () => finish(() => reject(new Error('aborted')))

    const timer = window.setTimeout(
      () =>
        finish(() =>
          reject(new Error('the run did not finish in time'))
        ),
      PATIENCE_MS
    )

    worker.onmessage = (event: MessageEvent<BacktestReply>) => {
      finish(() => resolve(event.data))
    }

    // Fired when the worker script itself fails to load or throws at the top
    // level. Without this the promise never settles and the panel shows a run
    // that is running forever.
    worker.onerror = (event) => {
      finish(() => reject(new Error(event.message || 'the run could not be started')))
    }
    worker.onmessageerror = () => {
      finish(() => reject(new Error('the run could not be read back')))
    }

    signal?.addEventListener('abort', onAbort, { once: true })

    try {
      worker.postMessage(message)
    } catch (uncopyable) {
      // Something in the message could not be cloned. Worth reporting as a
      // failure to start rather than a refusal, because the same run inline
      // will work.
      finish(() =>
        reject(uncopyable instanceof Error ? uncopyable : new Error('the run could not be sent'))
      )
    }
  })
}

export function getHardwareConcurrency(): number {
  if (typeof navigator !== 'undefined' && Number.isFinite(navigator.hardwareConcurrency)) {
    const cores = Math.floor(navigator.hardwareConcurrency)
    if (cores > 0) return cores
  }
  return 4
}

export function defaultPoolConcurrency(): number {
  return Math.max(1, Math.min(16, getHardwareConcurrency()))
}

export type BacktestPoolJobInput = Omit<BacktestPoolRunMessage, 'type' | 'jobId'>

export interface BacktestWorkerPool {
  readonly size: number
  runJob: (job: BacktestPoolJobInput, signal?: AbortSignal) => Promise<BacktestReply | null>
  dispose: () => void
}

/**
 * Persistent multi-worker pool initialized once with shared `(program, bars, contract, instrument)`.
 * Dispatches lightweight per-run `inputs` across all CPU cores simultaneously instead of
 * respawning workers and re-cloning full OHLCV history on every sweep iteration.
 */
export function createBacktestWorkerPool(
  base: Omit<BacktestPoolInitMessage, 'type'>,
  options: {
    concurrency?: number
    fallbackExecute?: (message: BacktestMessage, signal?: AbortSignal) => Promise<BacktestReply | null>
  } = {}
): BacktestWorkerPool {
  const requested = Math.max(1, Math.min(16, Math.round(options.concurrency ?? defaultPoolConcurrency())))
  const fallbackRun = (job: BacktestPoolJobInput, signal?: AbortSignal): Promise<BacktestReply | null> => {
    if (signal?.aborted) return Promise.resolve(null)
    if (!options.fallbackExecute) return Promise.resolve(null)
    return options.fallbackExecute(
      {
        program: job.program ?? base.program,
        bars: job.bars ?? base.bars,
        contract: job.contract ?? base.contract,
        inputs: job.inputs,
        instrument: job.instrument ?? base.instrument,
      },
      signal
    )
  }

  if (!workersAvailable()) {
    return {
      size: 1,
      runJob: fallbackRun,
      dispose: () => {},
    }
  }

  interface QueuedJob {
    jobId: number
    job: BacktestPoolJobInput
    signal?: AbortSignal
    settled: boolean
    timer: number | null
    abortListener?: () => void
    resolve: (reply: BacktestReply | null) => void
  }

  interface WorkerSlot {
    worker: Worker
    alive: boolean
    active: QueuedJob | null
  }

  const slots: WorkerSlot[] = []
  const queue: QueuedJob[] = []
  let disposed = false
  let nextJobId = 1

  const initMsg: BacktestPoolInitMessage = {
    type: 'init',
    program: base.program,
    bars: base.bars,
    contract: base.contract,
    instrument: base.instrument,
  }

  const settleItem = (item: QueuedJob, reply: BacktestReply | null) => {
    if (item.settled) return
    item.settled = true
    if (item.timer !== null) {
      window.clearTimeout(item.timer)
      item.timer = null
    }
    if (item.abortListener && item.signal) {
      item.signal.removeEventListener('abort', item.abortListener)
    }
    item.resolve(reply)
  }

  const pump = () => {
    if (disposed || queue.length === 0) return
    for (const slot of slots) {
      if (!slot.alive || slot.active !== null) continue
      while (queue.length > 0) {
        const next = queue.shift()!
        if (next.settled || next.signal?.aborted) {
          settleItem(next, null)
          continue
        }
        slot.active = next
        next.timer = window.setTimeout(() => {
          if (slot.active === next) {
            slot.active = null
            // Replace timed-out worker so future jobs aren't stalled
            slot.alive = false
            try {
              slot.worker.terminate()
            } catch {
              // ignore
            }
            settleItem(next, {
              ok: false,
              code: 'WORKER_TIMEOUT',
              message: 'The backtest worker timed out on this combination.',
            })
            pump()
          }
        }, PATIENCE_MS)

        try {
          const msg: BacktestPoolRunMessage = {
            type: 'run',
            jobId: next.jobId,
            inputs: next.job.inputs,
            ...(next.job.program !== undefined ? { program: next.job.program } : {}),
            ...(next.job.bars !== undefined ? { bars: next.job.bars } : {}),
            ...(next.job.contract !== undefined ? { contract: next.job.contract } : {}),
            ...(next.job.instrument !== undefined ? { instrument: next.job.instrument } : {}),
          }
          slot.worker.postMessage(msg)
        } catch {
          slot.active = null
          slot.alive = false
          try {
            slot.worker.terminate()
          } catch {
            // ignore
          }
          void fallbackRun(next.job, next.signal).then((r) => settleItem(next, r))
          pump()
        }
        break
      }
    }
  }

  for (let i = 0; i < requested; i++) {
    try {
      const worker = new Worker(new URL('./backtestWorkerEntry.ts', import.meta.url), {
        type: 'module',
      })
      const slot: WorkerSlot = { worker, alive: true, active: null }

      worker.onmessage = (event: MessageEvent<BacktestWorkerOutgoing>) => {
        const data = event.data
        if (!data || typeof data !== 'object' || !('type' in data) || data.type !== 'run-result') {
          return
        }
        const active = slot.active
        if (!active || active.jobId !== (data as BacktestPoolRunReply).jobId) return
        slot.active = null
        settleItem(active, (data as BacktestPoolRunReply).reply)
        pump()
      }

      const failSlot = () => {
        slot.alive = false
        try {
          worker.terminate()
        } catch {
          // ignore
        }
        const active = slot.active
        slot.active = null
        if (active && !active.settled) {
          void fallbackRun(active.job, active.signal).then((r) => settleItem(active, r))
        }
        pump()
      }

      worker.onerror = failSlot
      worker.onmessageerror = failSlot

      worker.postMessage(initMsg)
      slots.push(slot)
    } catch {
      // Partial pool still proceeds; falls back if zero workers spawned
      break
    }
  }

  if (slots.length === 0) {
    return {
      size: 1,
      runJob: fallbackRun,
      dispose: () => {},
    }
  }

  return {
    size: slots.length,
    runJob: (job, signal) => {
      if (disposed || signal?.aborted) return Promise.resolve(null)
      return new Promise((resolve) => {
        const item: QueuedJob = {
          jobId: nextJobId++,
          job,
          signal,
          settled: false,
          timer: null,
          resolve,
        }
        if (signal) {
          item.abortListener = () => settleItem(item, null)
          signal.addEventListener('abort', item.abortListener, { once: true })
        }
        queue.push(item)
        pump()
      })
    },
    dispose: () => {
      if (disposed) return
      disposed = true
      while (queue.length > 0) {
        const queued = queue.shift()!
        settleItem(queued, null)
      }
      for (const slot of slots) {
        slot.alive = false
        if (slot.active) {
          settleItem(slot.active, null)
          slot.active = null
        }
        try {
          slot.worker.terminate()
        } catch {
          // ignore
        }
      }
    },
  }
}

import { useCallback, useRef, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { contractQuantities, type ReadStrategies } from '@/lib/positionStrategies'
import type { BookMode, Position, PositionStrategies } from '@/types/trading'

export type StrategiesState =
  | { state: 'loading' | 'failed'; mode: BookMode | null }
  | ({ state: 'ready' } & ReadStrategies)

async function answerFor(mode: BookMode): Promise<PositionStrategies | null> {
  try {
    const answer = await tradingApi.getPositionStrategies(mode)
    const readable =
      answer.status === 'success' &&
      answer.mode === mode &&
      Array.isArray(answer.legs) &&
      Array.isArray(answer.undecided)
    return readable ? answer : null
  } catch {
    // The page says in words that the strategies could not be read, and the positions stay.
    return null
  }
}

/**
 * Which strategy holds what, read beside the positions and never in their way.
 *
 * `read` takes the positions just shown and the mode their answer carried. What is known about
 * that mode stays on screen until the new answer comes; what is known about the other mode goes
 * at once. Only the latest request may answer, so a slow one from before a refresh or a switch of
 * mode is dropped.
 */
export function usePositionStrategies() {
  const [strategies, setStrategies] = useState<StrategiesState>({ state: 'loading', mode: null })
  const latest = useRef<{ mode: BookMode; positions: Position[] } | null>(null)

  const read = useCallback(async (mode: BookMode, positions: Position[]) => {
    const request = { mode, positions }
    latest.current = request
    setStrategies((shown) => (shown.mode === mode ? shown : { state: 'loading', mode }))
    const answer = await answerFor(mode)
    if (latest.current !== request) return
    setStrategies(
      answer
        ? {
            state: 'ready',
            mode,
            legs: answer.legs,
            undecided: answer.undecided,
            quantities: contractQuantities(positions, mode),
          }
        : { state: 'failed', mode }
    )
  }, [])

  const readAgain = useCallback(async () => {
    if (latest.current) await read(latest.current.mode, latest.current.positions)
  }, [read])

  return { strategies, read, readAgain }
}

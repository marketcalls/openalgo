import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'
import { agentQueryKeys, listModels } from '@/api/agent'
import { engineKindOf, useEngineTitles } from './engines'

export interface ThreadEngine {
  /** The engine kind the open conversation runs on, or null. */
  kind: string | null
  /** That engine's title from the engines listing, once it has loaded. */
  title: string | null
  /** Set from a stored conversation's `engine_kind`, or null for a new one. */
  setKind: (kind: string | null) => void
  /**
   * Call on the start frame: the server accepted a turn on the picked row, or
   * the default. A turn that started before the model list answered is pinned
   * once it does, unless the page has opened another conversation meanwhile.
   */
  noteTurnStarted: () => void
}

/**
 * The engine the open conversation runs on, for the page that sends its turns.
 *
 * @param modelId - The row the next turn is sent with; null runs the default.
 */
export function useThreadEngine(modelId: number | null): ThreadEngine {
  const queryClient = useQueryClient()
  const [kind, setPinnedKind] = useState<string | null>(null)
  const conversationGeneration = useRef(0)
  const titles = useEngineTitles(kind !== null)

  const setKind = useCallback((next: string | null) => {
    conversationGeneration.current += 1
    setPinnedKind(next)
  }, [])

  const noteTurnStarted = () => {
    const startedIn = conversationGeneration.current
    queryClient
      .ensureQueryData({ queryKey: agentQueryKeys.models(), queryFn: listModels })
      .then((rows) => {
        if (conversationGeneration.current !== startedIn) return
        const row = rows.find((model) =>
          modelId === null ? model.is_default : model.id === modelId
        )
        const started = engineKindOf(row)
        if (started) setPinnedKind(started)
      })
      .catch(() => {
        // The pin stays unknown here; the chat route still refuses a model from outside it.
      })
  }

  return { kind, title: kind ? (titles.get(kind) ?? null) : null, setKind, noteTurnStarted }
}

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { agentQueryKeys, listModels } from '@/api/agent'
import { engineKindOf, useEngineTitles } from './engines'

export interface ThreadEngine {
  /** The engine kind the open conversation runs on, or null. */
  kind: string | null
  /** That engine's title from the engines listing, once it has loaded. */
  title: string | null
  /** Set from a stored conversation's `engine_kind`, or null for a new one. */
  setKind: (kind: string | null) => void
  /** Call on the start frame: the server accepted a turn on the picked row, or the default. */
  noteTurnStarted: () => void
}

/**
 * The engine the open conversation runs on, for the page that sends its turns.
 *
 * @param modelId - The row the next turn is sent with; null runs the default.
 */
export function useThreadEngine(modelId: number | null): ThreadEngine {
  const [kind, setKind] = useState<string | null>(null)
  const registered = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })
  const titles = useEngineTitles(kind !== null)

  const noteTurnStarted = () => {
    const rows = registered.data ?? []
    const row = rows.find((model) => (modelId === null ? model.is_default : model.id === modelId))
    const started = engineKindOf(row)
    if (started) setKind(started)
  }

  return { kind, title: kind ? (titles.get(kind) ?? null) : null, setKind, noteTurnStarted }
}

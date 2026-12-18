import { useQuery } from '@tanstack/react-query'
import { agentQueryKeys, listModels } from '@/api/agent'

/**
 * The catalogue's input window of the model the next turn runs on, or null
 * when the catalogue does not know it (an engine, an unlisted model).
 *
 * @param modelId - The model picked for the next turn; null for the default.
 */
export function useModelWindow(modelId: number | null): number | null {
  const models = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })
  const rows = models.data ?? []
  const row =
    modelId === null
      ? rows.find((model) => model.is_default)
      : rows.find((model) => model.id === modelId)
  return row?.context_window ?? null
}

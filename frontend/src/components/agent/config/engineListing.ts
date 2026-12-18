import type { QueryClient } from '@tanstack/react-query'
import { type EngineSnapshot, type EnginesListing, engineQueryKeys } from '@/api/agentEngines'

/** Put the engine a route answered with into the cached listing, in place of its old row. */
export function storeSnapshot(queryClient: QueryClient, engine: EngineSnapshot): void {
  queryClient.setQueryData<EnginesListing>(engineQueryKeys.list(), (listing) =>
    listing
      ? {
          ...listing,
          engines: listing.engines.map((row) => (row.kind === engine.kind ? engine : row)),
        }
      : listing
  )
}

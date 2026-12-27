import type { QueryClient } from '@tanstack/react-query'
import {
  type EngineKind,
  type EngineSnapshot,
  type EnginesListing,
  engineQueryKeys,
} from '@/api/agentEngines'

/** Whether the listing last read says a sign-in OpenAlgo started for `kind` is under way. */
export function listedSigningIn(queryClient: QueryClient, kind: EngineKind): boolean {
  const listing = queryClient.getQueryData<EnginesListing>(engineQueryKeys.list())
  return listing?.engines.some((row) => row.kind === kind && row.signing_in) === true
}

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

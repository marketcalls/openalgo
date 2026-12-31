import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  agentQueryKeys,
  type BotListing,
  type BotRef,
  type BotValues,
  BUILTIN_REF,
  updateBot,
} from '@/api/agent'

/**
 * Saves one or more of a bot's fields at once, the built-in bot's for
 * `builtin`, showing them in every list before the server answers and putting
 * the old values back if it refuses. One bot's saves reach the server in the
 * order they were made, so a quick on then off never ends on.
 */
export function useBotPatch(ref: BotRef) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `agent-bot-${ref}` },
    mutationFn: (values: BotValues) => updateBot(ref, values),
    onMutate: async (values) => {
      await queryClient.cancelQueries({ queryKey: agentQueryKeys.bots() })
      const before = queryClient.getQueryData<BotListing>(agentQueryKeys.bots())
      if (before) {
        queryClient.setQueryData<BotListing>(agentQueryKeys.bots(), patched(before, ref, values))
      }
      return { before }
    },
    onError: (_error, _values, context) => {
      if (context?.before) queryClient.setQueryData(agentQueryKeys.bots(), context.before)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots(), exact: true })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.botChanges(ref) })
    },
  })
}

function patched(listing: BotListing, ref: BotRef, values: BotValues): BotListing {
  if (ref === BUILTIN_REF) return { ...listing, builtin: { ...listing.builtin, ...values } }
  return {
    ...listing,
    bots: listing.bots.map((bot) => (bot.id === ref ? { ...bot, ...values } : bot)),
  }
}

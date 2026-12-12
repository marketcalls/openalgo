import { useMutation, useQueryClient } from '@tanstack/react-query'
import { agentQueryKeys, type BotListing, type BotValues, updateBot } from '@/api/agent'

/**
 * Saves one or more of a bot's fields at once, showing them in every list
 * before the server answers and putting the old values back if it refuses.
 * One bot's saves reach the server in the order they were made, so a quick
 * on then off never ends on.
 */
export function useBotPatch(botId: number | null) {
  const queryClient = useQueryClient()
  return useMutation({
    scope: { id: `agent-bot-${botId ?? 'builtin'}` },
    mutationFn: (values: BotValues) => {
      if (botId === null) throw new Error('The built-in bot has no settings to change')
      return updateBot(botId, values)
    },
    onMutate: async (values) => {
      await queryClient.cancelQueries({ queryKey: agentQueryKeys.bots() })
      const before = queryClient.getQueryData<BotListing>(agentQueryKeys.bots())
      if (before) {
        queryClient.setQueryData<BotListing>(agentQueryKeys.bots(), {
          ...before,
          bots: before.bots.map((bot) => (bot.id === botId ? { ...bot, ...values } : bot)),
        })
      }
      return { before }
    },
    onError: (_error, _values, context) => {
      if (context?.before) queryClient.setQueryData(agentQueryKeys.bots(), context.before)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots(), exact: true })
      if (botId !== null) {
        void queryClient.invalidateQueries({ queryKey: agentQueryKeys.botChanges(botId) })
      }
    },
  })
}

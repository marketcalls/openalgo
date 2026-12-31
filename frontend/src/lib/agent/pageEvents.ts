import { type QueryClient, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { agentQueryKeys } from '@/api/agent'
import { type EngineKind, engineQueryKeys } from '@/api/agentEngines'
import { useSocketContext } from '@/components/socket/SocketProvider'
import { isStatusStep, putChatStep } from './liveStatus'

/** The events `services/agent/events.py` pushes; each names what changed, never the data. */
export const AGENT_EVENTS = {
  engines: 'agent_engines',
  conversations: 'agent_conversations',
  signIn: 'agent_sign_in',
  bots: 'agent_bots',
  checkBacks: 'agent_check_backs',
  routines: 'agent_routines',
  watches: 'agent_watches',
  inbox: 'agent_inbox',
  channels: 'agent_channels',
  queue: 'agent_queue',
  status: 'agent_status',
} as const

/**
 * What `agent_conversations` carries: the chat, whether a turn runs in it, and
 * `written: 'report'` once a routine's report was written into it outside a turn.
 */
export interface ConversationsEvent {
  conversation_id?: unknown
  running?: unknown
  written?: unknown
}

function isConversationList(key: readonly unknown[]): boolean {
  return (
    key[0] === agentQueryKeys.all[0] &&
    key[1] === 'conversations' &&
    typeof key[2] === 'object' &&
    key[2] !== null
  )
}

function signInKey(provider: unknown): readonly unknown[] | null {
  if (provider === 'chatgpt') return agentQueryKeys.chatgpt()
  if (
    provider === 'claude_code' ||
    provider === 'codex' ||
    provider === 'grok' ||
    provider === 'opencode' ||
    provider === 'antigravity' ||
    provider === 'grok_build'
  ) {
    return engineQueryKeys.signIn(provider as EngineKind)
  }
  return null
}

function listen(client: QueryClient) {
  return {
    engines: () => {
      void client.invalidateQueries({ queryKey: engineQueryKeys.list() })
      void client.invalidateQueries({ queryKey: agentQueryKeys.models() })
      void client.invalidateQueries({ queryKey: agentQueryKeys.status() })
    },
    conversations: (payload?: ConversationsEvent) => {
      if (typeof payload?.conversation_id === 'number' && typeof payload.running === 'boolean') {
        putChatStep(payload.conversation_id, null)
      }
      void client.invalidateQueries({ predicate: (query) => isConversationList(query.queryKey) })
    },
    status: (payload?: { conversation_id?: unknown; step?: unknown }) => {
      if (typeof payload?.conversation_id !== 'number' || !isStatusStep(payload.step)) return
      putChatStep(payload.conversation_id, payload.step)
    },
    signIn: (payload?: { provider?: unknown }) => {
      const key = signInKey(payload?.provider)
      if (key) void client.invalidateQueries({ queryKey: key })
    },
    bots: () => void client.invalidateQueries({ queryKey: agentQueryKeys.bots() }),
    checkBacks: (payload?: { conversation_id?: unknown }) => {
      void client.invalidateQueries({ queryKey: agentQueryKeys.activeCheckBacks() })
      if (typeof payload?.conversation_id !== 'number') return
      void client.invalidateQueries({
        queryKey: agentQueryKeys.checkBacks(payload.conversation_id),
      })
    },
    watches: (payload?: { conversation_id?: unknown }) => {
      void client.invalidateQueries({ queryKey: agentQueryKeys.activeWatches() })
      if (typeof payload?.conversation_id !== 'number') return
      void client.invalidateQueries({ queryKey: agentQueryKeys.watches(payload.conversation_id) })
    },
    routines: () => void client.invalidateQueries({ queryKey: agentQueryKeys.routines() }),
    inbox: () => void client.invalidateQueries({ queryKey: agentQueryKeys.inbox() }),
    channels: () => void client.invalidateQueries({ queryKey: agentQueryKeys.channels() }),
    queue: (payload?: { conversation_id?: unknown }) => {
      if (typeof payload?.conversation_id !== 'number') return
      void client.invalidateQueries({ queryKey: agentQueryKeys.queue(payload.conversation_id) })
      void client.invalidateQueries({ predicate: (query) => isConversationList(query.queryKey) })
    },
    caughtUp: () => void client.invalidateQueries({ queryKey: agentQueryKeys.all }),
  }
}

/**
 * Keeps the agent's queries current from the server's pushed events, on the
 * app's one Socket.IO connection. Each connect, the first one and every
 * reconnect, asks every agent route again: an event sent while the socket was
 * still opening or was down is not sent twice.
 */
export function useAgentEvents(): void {
  const { socket } = useSocketContext()
  const client = useQueryClient()
  useEffect(() => {
    if (!socket) return
    const on = listen(client)
    socket.on(AGENT_EVENTS.engines, on.engines)
    socket.on(AGENT_EVENTS.conversations, on.conversations)
    socket.on(AGENT_EVENTS.signIn, on.signIn)
    socket.on(AGENT_EVENTS.bots, on.bots)
    socket.on(AGENT_EVENTS.checkBacks, on.checkBacks)
    socket.on(AGENT_EVENTS.routines, on.routines)
    socket.on(AGENT_EVENTS.watches, on.watches)
    socket.on(AGENT_EVENTS.inbox, on.inbox)
    socket.on(AGENT_EVENTS.channels, on.channels)
    socket.on(AGENT_EVENTS.queue, on.queue)
    socket.on(AGENT_EVENTS.status, on.status)
    socket.on('connect', on.caughtUp)
    return () => {
      socket.off(AGENT_EVENTS.engines, on.engines)
      socket.off(AGENT_EVENTS.conversations, on.conversations)
      socket.off(AGENT_EVENTS.signIn, on.signIn)
      socket.off(AGENT_EVENTS.bots, on.bots)
      socket.off(AGENT_EVENTS.checkBacks, on.checkBacks)
      socket.off(AGENT_EVENTS.routines, on.routines)
      socket.off(AGENT_EVENTS.watches, on.watches)
      socket.off(AGENT_EVENTS.inbox, on.inbox)
      socket.off(AGENT_EVENTS.channels, on.channels)
      socket.off(AGENT_EVENTS.queue, on.queue)
      socket.off(AGENT_EVENTS.status, on.status)
      socket.off('connect', on.caughtUp)
    }
  }, [socket, client])
}

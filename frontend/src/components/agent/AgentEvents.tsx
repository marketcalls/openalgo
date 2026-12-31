import { useAgentEvents } from '@/lib/agent/pageEvents'

/** Mounted once inside the socket provider, so every page's agent queries follow the server. */
export function AgentEvents() {
  useAgentEvents()
  return null
}

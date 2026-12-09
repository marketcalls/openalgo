import { useEffect, useRef } from 'react'
import { MCP_SIGN_IN_CHANNEL } from '@/api/agentMcp'

/**
 * Calls `onTold` when OpenAlgo's sign-in page, in another tab, says a sign-in
 * finished, so a page waiting on it checks at once rather than at its next
 * poll. The message carries no secret; the page still asks the server.
 */
export function useSignInTold(active: boolean, onTold: () => void): void {
  const latest = useRef(onTold)
  latest.current = onTold
  useEffect(() => {
    if (!active || typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel(MCP_SIGN_IN_CHANNEL)
    channel.onmessage = () => latest.current()
    return () => channel.close()
  }, [active])
}

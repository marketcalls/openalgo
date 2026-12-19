/**
 * The /agent surface.
 *
 * The page is gated on configuration: until a model is configured and its
 * credentials have been tested, there is nothing useful to chat with, so the
 * setup view is what renders.
 *
 * **The gate is `components/agent/AgentSetupGate`, not a copy of it.** This
 * page had the first version, the chart panel needed the same behaviour, and
 * two copies of "what does an unconfigured agent say" is two answers that drift
 * the first time either is edited. `useAgentConfigured` is the one status query
 * and `AgentSetupGate` is the one thing it renders, so both surfaces agree, and
 * they share a query key so opening the second costs no second request.
 *
 * An unreachable status is read as "not configured" rather than as an error,
 * which is decided inside that hook. That is the honest reading: a status call
 * that cannot be answered is not evidence that a working agent is sitting
 * behind it.
 *
 * The route lives under `FullWidthLayout`, which renders no navigation of its
 * own, so this page renders the app frame (`AppChrome`) itself. The layout
 * gives it an `h-screen` flex column with `overflow-hidden`, so everything
 * inside the frame is one `flex-1 min-h-0` region: the height comes from the
 * viewport rather than from a `calc()` that has to guess how tall the chrome
 * around it is.
 */

import type { ReactNode } from 'react'
import { AgentSetupGate, useAgentConfigured } from '@/components/agent/AgentSetupGate'
import { ChatGptSignInAgainBanner } from '@/components/agent/ChatGptSignInAgainBanner'
import { AppChrome } from '@/components/layout/AppChrome'
import { useEngineSetupReason } from '@/lib/agent/engines'
import AgentChat from './AgentChat'

/**
 * The frame plus the one region everything else fills.
 *
 * `min-h-0` is load-bearing: a flex item's default `min-height: auto` refuses
 * to shrink below its content, so without it a long thread grows this region
 * past the viewport and the composer walks off the bottom of the screen
 * instead of staying pinned.
 */
function AgentShell({ children }: { children: ReactNode }) {
  return (
    // The chat keeps its width with the rail folded, and its height on phones
    // with no bottom bar (decision 49).
    <AppChrome fill railCollapsed bottomBar={false}>
      <ChatGptSignInAgainBanner />
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{children}</div>
    </AppChrome>
  )
}

export default function AgentIndex() {
  const { configured, loading } = useAgentConfigured()
  const engineReason = useEngineSetupReason(!loading && !configured)

  if (loading) {
    return (
      <AgentShell>
        <div className="flex min-h-0 flex-1 items-center justify-center">
          <span className="text-sm text-muted-foreground">Checking agent configuration</span>
        </div>
      </AgentShell>
    )
  }

  if (!configured) {
    return (
      <AgentShell>
        {/* Scrolls on a short viewport rather than clipping, which the
            layout's overflow-hidden would otherwise do. */}
        <div className="min-h-0 flex-1 overflow-y-auto">
          <AgentSetupGate reason={engineReason} />
        </div>
      </AgentShell>
    )
  }

  return (
    <AgentShell>
      <AgentChat />
    </AgentShell>
  )
}

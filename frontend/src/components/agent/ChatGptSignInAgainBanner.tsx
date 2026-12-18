import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { agentQueryKeys, getChatGptStatus } from '@/api/agent'
import { Button } from '@/components/ui/button'

export const SIGN_IN_AGAIN_DISMISSED_KEY = 'oa-agent-chatgpt-sign-in-again-dismissed'

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(SIGN_IN_AGAIN_DISMISSED_KEY) === '1'
  } catch {
    return false
  }
}

function writeDismissed(): void {
  try {
    window.localStorage.setItem(SIGN_IN_AGAIN_DISMISSED_KEY, '1')
  } catch {
    // Not remembered; the banner stays hidden for this page.
  }
}

export function ChatGptSignInAgainBanner() {
  const [dismissed, setDismissed] = useState(readDismissed)
  const { data } = useQuery({
    queryKey: agentQueryKeys.chatgpt(),
    queryFn: getChatGptStatus,
    enabled: !dismissed,
    retry: false,
    staleTime: 60_000,
  })

  if (dismissed || !data?.old_sign_in_removed || data.authorised) return null

  return (
    <section
      aria-label="Sign in to ChatGPT again"
      className="flex shrink-0 flex-wrap items-center gap-3 border-b border-amber-500 bg-amber-50 px-4 py-2 text-sm text-amber-900 sm:px-6 dark:border-amber-600 dark:bg-amber-950/50 dark:text-amber-200"
    >
      <p className="min-w-0 flex-1">
        Sign in to ChatGPT again. OpenAlgo now connects to your ChatGPT plan through OpenAI's own
        Sign in with ChatGPT, so your earlier sign-in was removed, and your chatgpt/ models cannot
        run until you sign in again.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button asChild size="sm">
          <Link to="/agent/config">Sign in again</Link>
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={() => {
            writeDismissed()
            setDismissed(true)
          }}
        >
          Dismiss
        </Button>
      </div>
    </section>
  )
}

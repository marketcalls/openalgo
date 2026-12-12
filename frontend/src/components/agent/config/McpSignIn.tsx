import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  cancelMcpSignIn,
  getMcpSignInStatus,
  type McpConnector,
  type McpSignInStatus,
  mcpErrorMessage,
  mcpQueryKeys,
  signOutMcpConnector,
  startMcpSignIn,
} from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { useSignInTold } from './mcpSignInTold'

const POLL_MS = 1500

function endedSentence(flow: McpSignInStatus, title: string): string | null {
  switch (flow.state) {
    case 'failed':
      return flow.message ?? `Signing in to ${title} did not finish. Press Sign in to try again.`
    case 'expired':
      return 'The sign-in took too long and was ended. Press Sign in to start again.'
    default:
      return null
  }
}

/**
 * One connector's OAuth sign-in. Kept by the row, not its details, so a sign-in
 * finished while the details are closed still runs the test.
 */
/** What a sign-in needs to know of its connector. */
export type SignInTarget = Pick<McpConnector, 'key' | 'title'>

export function useMcpSignIn(connector: SignInTarget, onSignedIn: () => void) {
  const queryClient = useQueryClient()
  const { key, title } = connector
  const [flow, setFlow] = useState<McpSignInStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const refreshList = () => queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })

  const settle = (next: McpSignInStatus) => {
    setFlow(next.state === 'succeeded' || next.state === 'cancelled' ? null : next)
    void refreshList()
    if (next.state === 'succeeded') onSignedIn()
  }

  const flowId = flow?.state === 'waiting' ? flow.flow_id : null
  useSignInTold(flowId !== null, () => {
    void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.signIn(key, flowId ?? '') })
  })
  useQuery({
    queryKey: mcpQueryKeys.signIn(key, flowId ?? ''),
    queryFn: async () => {
      if (!flowId) return null
      try {
        const next = await getMcpSignInStatus(key, flowId)
        if (next.state !== 'waiting') settle(next)
        return next
      } catch (cause) {
        setFlow(null)
        setError(
          mcpErrorMessage(
            cause,
            'OpenAlgo lost track of this sign-in. Press Sign in to start again.'
          )
        )
        return null
      }
    },
    enabled: flowId !== null,
    refetchInterval: POLL_MS,
    gcTime: 0,
    retry: false,
  })

  const cancel = useMutation({
    mutationFn: (id: string) => cancelMcpSignIn(key, id),
    onSettled: () => {
      setFlow(null)
      void refreshList()
    },
  })

  const start = useMutation({
    mutationFn: () => startMcpSignIn(key),
    onMutate: () => {
      setError(null)
      setFlow(null)
    },
    onSuccess: (started) => {
      if (started.state === 'succeeded') {
        settle(started)
        return
      }
      if (started.state !== 'waiting' || !started.authorization_url) {
        setError('OpenAlgo did not get a sign-in page back, so nothing was opened. Try again.')
        if (started.flow_id) cancel.mutate(started.flow_id)
        return
      }
      setFlow(started)
      window.open(started.authorization_url, '_blank', 'noopener,noreferrer')
    },
    onError: (cause) => {
      setError(
        mcpErrorMessage(cause, `OpenAlgo could not start signing in to ${title}. Try again.`)
      )
      void refreshList()
    },
  })

  const signOut = useMutation({
    mutationFn: () => signOutMcpConnector(key),
    onMutate: () => {
      setError(null)
      setFlow(null)
    },
    onSuccess: () => {
      void refreshList()
    },
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not sign out of ${title}. Try again.`)),
  })

  return { flow, error, start, cancel, signOut }
}

type SignIn = ReturnType<typeof useMcpSignIn>

function Waiting({
  title,
  flow,
  signIn,
}: {
  title: string
  flow: McpSignInStatus
  signIn: SignIn
}) {
  return (
    <div className="space-y-2 rounded-md border border-border bg-muted/40 p-3">
      <p className="text-sm">
        {title}'s sign-in page opened in a new tab. Sign in there, allow OpenAlgo, then press
        Connect on OpenAlgo's last check; this page notices on its own.
        {flow.authorization_url ? (
          <>
            {' '}
            If no tab opened,{' '}
            <a
              href={flow.authorization_url}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium underline underline-offset-4"
            >
              open the sign-in page
            </a>
            .
          </>
        ) : null}
      </p>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={signIn.cancel.isPending}
        onClick={() => signIn.cancel.mutate(flow.flow_id)}
      >
        {signIn.cancel.isPending ? 'Cancelling' : 'Cancel'}
      </Button>
    </div>
  )
}

/** A sign-in under way, or why the last one ended. Shown on every tab of the connector's page. */
export function McpSignInProgress({
  connector,
  signIn,
}: {
  connector: SignInTarget
  signIn: SignIn
}) {
  const { flow, error } = signIn
  const ended = flow ? endedSentence(flow, connector.title) : null
  if (flow?.state !== 'waiting' && !ended && !error) return null
  return (
    <div className="space-y-2">
      {flow?.state === 'waiting' ? (
        <Waiting title={connector.title} flow={flow} signIn={signIn} />
      ) : null}
      {ended ? (
        <p role="alert" className="text-sm text-destructive">
          {ended}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  )
}

/** Sign in or out of a custom connector that signs in with OAuth. */
export function McpSignInSection({
  connector,
  signIn,
}: {
  connector: McpConnector
  signIn: SignIn
}) {
  const state = connector.oauth?.state ?? 'none'
  const busy =
    signIn.start.isPending || signIn.signOut.isPending || signIn.flow?.state === 'waiting'
  if (state === 'needs_sign_in' || state === 'expired') {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 text-sm">
          {state === 'expired'
            ? 'OpenAlgo lost access. Reconnect to continue.'
            : `Sign-in required. ${connector.title}'s sign-in page opens in a new tab.`}
        </p>
        <Button type="button" size="sm" disabled={busy} onClick={() => signIn.start.mutate()}>
          {signIn.start.isPending ? 'Starting' : state === 'expired' ? 'Reconnect' : 'Sign in'}
        </Button>
      </div>
    )
  }
  if (state === 'signed_in') {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 text-xs text-muted-foreground">
          Signed in. OpenAlgo keeps the sign-in encrypted on this server and renews it on its own.
        </p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => signIn.signOut.mutate()}
        >
          {signIn.signOut.isPending ? 'Signing out' : 'Sign out'}
        </Button>
      </div>
    )
  }
  return null
}

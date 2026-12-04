import { useMutation } from '@tanstack/react-query'
import { answerEngineRequest, type EngineRequestDecision, isAlreadyAnswered } from '@/api/agent'
import { engineErrorMessage } from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import type { AgentEngineRequest, EngineRequestOutcome } from '@/lib/agent/engineRequests'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { MissingDetails, RequestedCall } from './ApprovalParts'
import { formatCountdown } from './config/deviceSignIn'
import { useSecondsLeft } from './config/useSecondsLeft'
import { McpActionRequest } from './McpActionRequest'

const APPROVED = 'Approved. The result follows below.'
const REJECTED = 'Rejected.'
const EXPIRED = 'Expired.'

function closedSentence(outcome: EngineRequestOutcome): string {
  if (outcome.status !== 'resolved') return EXPIRED
  switch (outcome.source) {
    case 'user':
      return outcome.decision === 'allow' ? APPROVED : REJECTED
    case 'timeout':
      return 'Expired after five minutes without an answer.'
    case 'disconnect':
      return 'Declined because the page closed.'
    case 'turn_end':
      return 'Declined because the reply ended.'
  }
}

export interface EngineRequestCardProps {
  item: AgentEngineRequest
  /** True while the turn that parked this call is still streaming. */
  live: boolean
}

export function EngineRequestCard({ item, live }: EngineRequestCardProps) {
  const { request, outcome } = item
  const appMode = useThemeStore((state) => state.appMode)
  const open = live && outcome.status === 'pending'
  const remaining = useSecondsLeft(open ? request.expires_at : null)
  const answer = useMutation({
    mutationFn: (decision: EngineRequestDecision) =>
      answerEngineRequest(request.run_id, request.request_id, decision),
  })

  const alreadyAnswered = answer.isError && isAlreadyAnswered(answer.error)
  const failure =
    answer.isError && !alreadyAnswered
      ? engineErrorMessage(answer.error, 'Your answer did not reach OpenAlgo. Try again.')
      : null
  const expired = remaining === 0
  const canAnswer = open && !expired && !answer.isPending && !answer.isSuccess && !alreadyAnswered

  let status: string
  if (!open) status = closedSentence(outcome)
  else if (answer.isSuccess) status = answer.variables === 'allow' ? APPROVED : REJECTED
  else if (alreadyAnswered) status = 'This request was already answered.'
  else if (answer.isPending) status = 'Sending your answer.'
  else if (expired || remaining === null) status = EXPIRED
  else status = `Expires in ${formatCountdown(remaining)}`

  return (
    <div
      className={cn(
        'space-y-2 rounded-lg border p-3',
        open
          ? 'border-amber-500/60 bg-amber-50 dark:border-amber-600/60 dark:bg-amber-950/40'
          : 'border-border bg-muted/30'
      )}
    >
      {open && (
        <p className="text-xs font-medium text-amber-900 dark:text-amber-200">
          This turn is waiting for your approval.
        </p>
      )}
      <p className="text-sm font-medium text-foreground">
        {request.summary || `The engine asks to run ${request.tool || 'a tool'}.`}
      </p>
      {open && request.kind === 'order' && appMode !== 'analyzer' && (
        <p className="text-xs font-medium text-red-700 dark:text-red-300">
          Analyzer mode is off. An approved order goes to your broker account.
        </p>
      )}
      <ul className="space-y-1">
        {request.kind === 'connector' ? (
          <McpActionRequest args={request.args} />
        ) : (
          <RequestedCall tool={request.tool} args={request.args} />
        )}
      </ul>
      {open && <MissingDetails missing={request.missing} />}
      <p className="text-xs tabular-nums text-muted-foreground">{status}</p>
      {open && failure && <p className="text-xs text-destructive">{failure}</p>}
      {open && (
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            onClick={() => answer.mutate('allow')}
            disabled={!canAnswer || request.missing.length > 0}
          >
            Approve
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => answer.mutate('deny')}
            disabled={!canAnswer}
          >
            Reject
          </Button>
        </div>
      )}
    </div>
  )
}

import { useState } from 'react'
import {
  answerEngineRequest,
  type EngineRequest,
  type EngineRequestDecision,
  isAlreadyAnswered,
} from '@/api/agent'
import { engineErrorMessage } from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { ROUTINE_CODE_TOOL, ROUTINE_RESUME_TOOL } from '@/lib/agent/automations'
import type { AgentEngineRequest, EngineRequestOutcome } from '@/lib/agent/engineRequests'
import { isSaveTool } from '@/lib/agent/saves'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { MissingDetails, RequestedCall } from './ApprovalParts'
import { CommandRequest } from './CommandRequest'
import { formatCountdown } from './config/deviceSignIn'
import { useSecondsLeft } from './config/useSecondsLeft'
import { McpActionRequest } from './McpActionRequest'
import { RoutineCodeRequest, RoutineResumeRequest } from './RoutineCodeRequest'
import { SaveRequest } from './SaveRequest'

const APPROVED = 'Approved. The result follows below.'
const SAVED = 'Saved. This exact command runs without asking from now on.'
const REJECTED = 'Rejected.'
const EXPIRED = 'Expired.'

function closedSentence(outcome: EngineRequestOutcome): string {
  if (outcome.status !== 'resolved') return EXPIRED
  switch (outcome.source) {
    case 'user':
      return outcome.decision === 'allow' ? APPROVED : REJECTED
    case 'routine':
      return 'Approved by its routine, which trades on its own. The result follows below.'
    case 'timeout':
      return 'Expired after five minutes without an answer.'
    case 'disconnect':
      return 'Declined because the page closed.'
    case 'turn_end':
      return 'Declined because the reply ended.'
  }
}

type AnswerState =
  | { status: 'idle' }
  | { status: 'sending' }
  | { status: 'sent'; decision: EngineRequestDecision; saved: boolean }
  | { status: 'already_answered' }
  | { status: 'failed'; message: string }

function openSentence(answer: AnswerState, remaining: number | null): string {
  switch (answer.status) {
    case 'sent':
      if (answer.saved) return SAVED
      return answer.decision === 'allow' ? APPROVED : REJECTED
    case 'already_answered':
      return 'This request was already answered.'
    case 'sending':
      return 'Sending your answer.'
    default:
      return remaining ? `Expires in ${formatCountdown(remaining)}` : EXPIRED
  }
}

function AnswerControls({ request }: { request: EngineRequest }) {
  const appMode = useThemeStore((state) => state.appMode)
  const remaining = useSecondsLeft(request.expires_at)
  const [answer, setAnswer] = useState<AnswerState>({ status: 'idle' })

  async function send(decision: EngineRequestDecision, remember = false) {
    setAnswer({ status: 'sending' })
    try {
      await answerEngineRequest(request.run_id, request.request_id, decision, undefined, remember)
      setAnswer({ status: 'sent', decision, saved: remember })
    } catch (error) {
      setAnswer(
        isAlreadyAnswered(error)
          ? { status: 'already_answered' }
          : {
              status: 'failed',
              message: engineErrorMessage(error, 'Your answer did not reach OpenAlgo. Try again.'),
            }
      )
    }
  }

  const canAnswer = Boolean(remaining) && (answer.status === 'idle' || answer.status === 'failed')
  const command = request.kind === 'command'
  const canSave = command && request.args.may_save === true

  return (
    <>
      {request.kind === 'order' && request.paper && (
        <p className="text-xs font-medium text-muted-foreground">
          This bot trades on paper. An approved order goes to the sandbox.
        </p>
      )}
      {request.kind === 'order' && !request.paper && appMode !== 'analyzer' && (
        <p className="text-xs font-medium text-red-700 dark:text-red-300">
          Analyzer mode is off. An approved order goes to your broker account.
        </p>
      )}
      <MissingDetails missing={request.missing} />
      <p className="text-xs tabular-nums text-muted-foreground">
        {openSentence(answer, remaining)}
      </p>
      {answer.status === 'failed' && <p className="text-xs text-destructive">{answer.message}</p>}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          onClick={() => void send('allow')}
          disabled={!canAnswer || request.missing.length > 0}
        >
          {command ? 'Approve once' : 'Approve'}
        </Button>
        {canSave && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void send('allow', true)}
            disabled={!canAnswer || request.missing.length > 0}
          >
            Always allow this command
          </Button>
        )}
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => void send('deny')}
          disabled={!canAnswer}
        >
          {command ? 'Deny' : 'Reject'}
        </Button>
      </div>
    </>
  )
}

/**
 * The parked call as the API turn's confirm card shows the same call; a
 * routine's card carries its own headline, so it takes no summary above it.
 */
function RequestedItem({ request }: { request: EngineRequest }) {
  if (request.kind === 'connector') return <McpActionRequest args={request.args} />
  if (request.kind === 'command') return <CommandRequest args={request.args} />
  if (request.kind === 'confirmation' && request.tool === ROUTINE_CODE_TOOL) {
    return <RoutineCodeRequest args={request.args} missing={request.missing} />
  }
  if (request.kind === 'confirmation' && request.tool === ROUTINE_RESUME_TOOL) {
    return <RoutineResumeRequest args={request.args} missing={request.missing} />
  }
  if (request.kind === 'confirmation' && isSaveTool(request.tool)) {
    return <SaveRequest tool={request.tool} args={request.args} missing={request.missing} />
  }
  return <RequestedCall tool={request.tool} args={request.args} />
}

function hasOwnHeadline(request: EngineRequest): boolean {
  return (
    request.kind === 'confirmation' &&
    (request.tool === ROUTINE_CODE_TOOL ||
      request.tool === ROUTINE_RESUME_TOOL ||
      isSaveTool(request.tool))
  )
}

export interface EngineRequestCardProps {
  item: AgentEngineRequest
  /** True while the turn that parked this call is still streaming. */
  live: boolean
}

export function EngineRequestCard({ item, live }: EngineRequestCardProps) {
  const { request, outcome } = item
  const open = live && outcome.status === 'pending'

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
      {!hasOwnHeadline(request) && (
        <p className="text-sm font-medium text-foreground">
          {request.summary || `The engine asks to run ${request.tool || 'a tool'}.`}
        </p>
      )}
      <ul className="space-y-1">
        <RequestedItem request={request} />
      </ul>
      {open ? (
        <AnswerControls request={request} />
      ) : (
        <p className="text-xs text-muted-foreground">{closedSentence(outcome)}</p>
      )}
    </div>
  )
}

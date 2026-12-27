import type {
  EngineRequest,
  EngineRequestDecision,
  EngineRequestKind,
  EngineRequestResolution,
  EngineRequestSource,
} from '@/api/agent'

/**
 * Where a parked engine call stands. `ended` is a request whose turn closed,
 * or whose conversation was reloaded, before any outcome arrived.
 */
export type EngineRequestOutcome =
  | { status: 'pending' }
  | { status: 'resolved'; decision: EngineRequestDecision; source: EngineRequestSource }
  | { status: 'ended' }

export interface AgentEngineRequest {
  request: EngineRequest
  outcome: EngineRequestOutcome
  /** The length of the prose when it arrived, so the card sits where the turn paused. */
  at: number
  /** How many visualizations the turn held when it arrived. */
  vizBefore: number
}

type Loose<T> = { [K in keyof T]?: unknown }

const SOURCES: readonly EngineRequestSource[] = [
  'user',
  'routine',
  'level',
  'timeout',
  'disconnect',
  'turn_end',
  'asked',
]

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

const KINDS: readonly EngineRequestKind[] = ['order', 'connector', 'command', 'confirmation']

export function readEngineRequest(entry: Loose<EngineRequest>): EngineRequest {
  return {
    run_id: text(entry.run_id),
    request_id: text(entry.request_id),
    // An unknown kind is read as an order, which is the card that warns.
    kind: KINDS.find((known) => known === entry.kind) ?? 'order',
    tool: text(entry.tool),
    server: typeof entry.server === 'string' ? entry.server : null,
    args: isRecord(entry.args) ? entry.args : {},
    summary: text(entry.summary),
    missing: Array.isArray(entry.missing)
      ? entry.missing.filter((name): name is string => typeof name === 'string')
      : [],
    expires_at:
      typeof entry.expires_at === 'number' && Number.isFinite(entry.expires_at)
        ? entry.expires_at
        : 0,
    paper: entry.paper === true,
    level: typeof entry.level === 'string' && entry.level ? entry.level : null,
  }
}

export function withResolution(
  requests: readonly AgentEngineRequest[],
  entry: Loose<EngineRequestResolution>
): AgentEngineRequest[] {
  const decision = entry.decision === 'allow' || entry.decision === 'deny' ? entry.decision : null
  const source = SOURCES.find((known) => known === entry.source)
  if (!decision || !source) return [...requests]
  const requestId = text(entry.request_id)
  return requests.map((item) =>
    item.request.request_id === requestId
      ? { ...item, outcome: { status: 'resolved', decision, source } }
      : item
  )
}

export function withPendingEnded(requests: readonly AgentEngineRequest[]): AgentEngineRequest[] {
  return requests.map((item) =>
    item.outcome.status === 'pending' ? { ...item, outcome: { status: 'ended' } } : item
  )
}

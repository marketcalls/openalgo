import type { ToolCall } from '@/api/agent'
import { toolStepLabel } from './toolStepLabel'

/**
 * The server's word that a call did not go through, from a `tool_end` frame or a
 * stored call, as the fields a `ToolCall` keeps.
 */
export function failureOf(source: {
  failed?: unknown
  reason?: unknown
}): Pick<ToolCall, 'failed' | 'reason'> {
  if (source.failed !== true) return {}
  return typeof source.reason === 'string' && source.reason
    ? { failed: true, reason: source.reason }
    : { failed: true }
}

export interface FailedAction {
  id: string
  text: string
}

/**
 * The calls of a turn that would have changed something and did not, in plain
 * words. Both are the server's word on every model kind: which calls change
 * something (`ToolCall.writes`) and which did not go through (`ToolCall.failed`).
 * They show even while tool steps are hidden: a trader must always see an
 * order, a save or a connector's action that failed.
 */
export function failedActions(tools: readonly ToolCall[]): FailedAction[] {
  const failed: FailedAction[] = []
  for (const tool of tools) {
    if (tool.writes !== true || tool.failed !== true) continue
    failed.push({
      id: tool.id,
      text: `${toolStepLabel(tool)} did not go through. ${tool.reason ?? 'It returned an error.'}`,
    })
  }
  return failed
}

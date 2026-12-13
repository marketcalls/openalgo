import type { ToolCall } from '@/api/agent'
import { toolStepLabel } from './toolStepLabel'

/** The block the server wraps a tool's result in for the model (`prompts.wrap_tool_result`). */
const TOOL_RESULT_BLOCK = /^\s*<tool_result\b[^>]*>\n?([\s\S]*?)\n?<\/tool_result>\s*$/

/** The refusal a call returned, as the broker or the platform worded it. */
function refusalOf(result: unknown): string | null {
  let value = result
  if (typeof value === 'string') {
    try {
      value = JSON.parse(TOOL_RESULT_BLOCK.exec(value)?.[1] ?? value)
    } catch {
      return null
    }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  if (record.status !== 'error' && record.ok !== false) return null
  return typeof record.message === 'string' && record.message
    ? record.message
    : 'It returned an error.'
}

export interface FailedAction {
  id: string
  text: string
}

/**
 * The calls of a turn that would have changed something and did not, in plain
 * words. Which calls change something is the server's word (`ToolCall.writes`),
 * on every model kind. They show even while tool steps are hidden: a trader
 * must always see an order, a save or a connector's action that failed.
 */
export function failedActions(tools: readonly ToolCall[]): FailedAction[] {
  const failed: FailedAction[] = []
  for (const tool of tools) {
    if (tool.writes !== true || tool.loaded || tool.misnamed) continue
    const reason = refusalOf(tool.result)
    if (tool.ok !== false && reason === null) continue
    failed.push({
      id: tool.id,
      text: `${toolStepLabel(tool)} did not go through. ${reason ?? 'It returned an error.'}`,
    })
  }
  return failed
}

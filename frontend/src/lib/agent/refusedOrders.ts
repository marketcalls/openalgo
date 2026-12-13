import type { ToolCall } from '@/api/agent'
import { toolStepLabel } from './toolStepLabel'

/** The tools that change the account, each one approved by the trader. */
const ORDER_TOOLS = new Set([
  'place_order',
  'place_smart_order',
  'modify_order',
  'cancel_order',
  'cancel_all_orders',
  'close_position',
  'close_all_positions',
])

function bareName(name: string): string {
  return name.replace(/^mcp__.+?__(?=.)/, '')
}

/** The refusal an order tool returned, as the broker or the platform worded it. */
function refusalOf(result: unknown): string | null {
  let value = result
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      return null
    }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  return record.status === 'error' && typeof record.message === 'string' && record.message
    ? record.message
    : null
}

export interface RefusedOrder {
  id: string
  text: string
}

/**
 * The order steps of a turn that did not go through, in plain words. They show
 * even while tool steps are hidden: a trader must always see an order that was
 * refused.
 */
export function refusedOrders(tools: readonly ToolCall[]): RefusedOrder[] {
  const refused: RefusedOrder[] = []
  for (const tool of tools) {
    if (!ORDER_TOOLS.has(bareName(tool.name)) || tool.loaded || tool.misnamed) continue
    const reason = refusalOf(tool.result)
    if (tool.ok !== false && reason === null) continue
    refused.push({
      id: tool.id,
      text: `${toolStepLabel(tool)} did not go through. ${reason ?? 'It returned an error.'}`,
    })
  }
  return refused
}

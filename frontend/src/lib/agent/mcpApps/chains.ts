/**
 * Calls that draw one connector view in steps, shown as that view's final drawing.
 *
 * A connector may draw in steps: each call shows the drawing so far and the
 * next call carries on from it. The chat shows such a chain as one view, the
 * last one, once the model has moved on. Decided from the turn's steps alone,
 * so a chat saved before the rule reads the same way.
 */

import type { ToolCall } from '@/api/agent'
import { connectorOf } from './app'

/** The shortest run of letters and digits read as an id a call returned. */
const MIN_ID_CHARS = 10
const ID = /[A-Za-z0-9_-]{10,}/g

function asText(value: unknown): string {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return ''
  }
}

function innerTool(tool: ToolCall): string | null {
  const value = tool.args?.tool
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

/** The connector and tool a call ran, as one key; null for a call to no connector. */
export function viewKey(tool: ToolCall): string | null {
  if (tool.app) return `${tool.app.server}\u0000${tool.app.tool}`
  const server = connectorOf(tool)
  const inner = innerTool(tool)
  return server && inner ? `${server.toLowerCase()}\u0000${inner}` : null
}

/** The ids an earlier call's answer returned that its own arguments did not hold. */
function returnedIds(earlier: ToolCall): Set<string> {
  const sent = asText(earlier.args)
  const ids = new Set<string>()
  for (const match of asText(earlier.result).matchAll(ID)) {
    const id = match[0]
    if (id.length >= MIN_ID_CHARS && /\d/.test(id) && /[A-Za-z]/.test(id) && !sent.includes(id)) {
      ids.add(id)
    }
  }
  return ids
}

/**
 * Whether `later` carries on the view `earlier` showed.
 *
 * It does when it ran the same connector tool and either names an id the
 * earlier answer returned, or follows it with nothing between but calls to the
 * same connector and no prose.
 *
 * @param earlier - A call that showed a view.
 * @param later - A later call in the same turn.
 * @param between - The calls between them.
 */
export function continuesView(
  earlier: ToolCall,
  later: ToolCall,
  between: readonly ToolCall[]
): boolean {
  const key = viewKey(earlier)
  if (key === null || viewKey(later) !== key) return false
  const sent = asText(later.args)
  for (const id of returnedIds(earlier)) if (sent.includes(id)) return true
  const server = earlier.app?.server ?? connectorOf(earlier)
  return earlier.at === later.at && between.every((tool) => connectorOf(tool) === server)
}

/** One chain of view calls: the indexes of its calls that showed a view, in order. */
export interface ViewChain {
  links: number[]
}

/**
 * The turn's view chains, by the index of each call that showed a view.
 *
 * @param tools - The turn's calls, in dispatch order.
 * @returns For each such call, its chain; a call that starts no chain and
 *   continues none has a chain of its own.
 */
export function viewChains(tools: readonly ToolCall[]): Map<number, ViewChain> {
  const chains = new Map<number, ViewChain>()
  const latest = new Map<string, number>()
  tools.forEach((tool, index) => {
    if (tool.ok !== true || !tool.app) return
    const key = viewKey(tool)
    if (key === null) return
    const previous = latest.get(key)
    const chain =
      previous !== undefined &&
      continuesView(tools[previous], tool, tools.slice(previous + 1, index))
        ? (chains.get(previous) as ViewChain)
        : { links: [] }
    chain.links.push(index)
    chains.set(index, chain)
    latest.set(key, index)
  })
  return chains
}

/**
 * Whether the model is still drawing the view whose latest call is `last`: the
 * turn streams, no prose came after it, and every call after it reached the
 * same connector.
 *
 * @param tools - The turn's calls, in dispatch order.
 * @param last - The index of the chain's latest call.
 * @param live - Whether the turn streams.
 * @param textLength - The answer's length so far, in UTF-16 code units.
 */
export function stillDrawing(
  tools: readonly ToolCall[],
  last: number,
  live: boolean,
  textLength: number
): boolean {
  if (!live) return false
  const tool = tools[last]
  if (typeof tool.at === 'number' && textLength > tool.at) return false
  const server = tool.app?.server ?? connectorOf(tool)
  return tools.slice(last + 1).every((later) => connectorOf(later) === server)
}

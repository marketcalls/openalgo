/**
 * A connector tool's own view on a tool call, and what a chat used, as the chat reads them.
 *
 * Security: a view reaches the page only through `readMcpApp`, from an
 * `mcp_app` frame or a stored tool call. It names a page by its digest, which
 * the chat fetches from OpenAlgo's own route for this chat; the input and
 * result go to the view's frame and are never drawn as markup here.
 */

import type { AgentMcpApp, ToolCall } from '@/api/agent'

const SERVER_KEY = /^[a-z][a-z0-9_]{1,31}$/
const PAGE_DIGEST = /^[0-9a-f]{64}$/
const MAX_NAME_CHARS = 200

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function name(value: unknown): string {
  return typeof value === 'string' ? value.trim().slice(0, MAX_NAME_CHARS) : ''
}

/**
 * The view an `mcp_app` frame or a stored call carries, checked; null for anything else.
 *
 * @param value - The frame, or a stored call's `app`.
 */
export function readMcpApp(value: unknown): AgentMcpApp | null {
  if (!isRecord(value)) return null
  const server = value.server
  const page = value.page
  if (typeof server !== 'string' || !SERVER_KEY.test(server)) return null
  if (typeof page !== 'string' || !PAGE_DIGEST.test(page)) return null
  const tool = name(value.tool)
  if (!tool) return null
  return {
    server,
    server_title: name(value.server_title) || server,
    tool,
    tool_title: name(value.tool_title) || tool,
    page,
    input: isRecord(value.input) ? value.input : {},
    result: isRecord(value.result) ? value.result : { content: [] },
  }
}

/** The tool definition a view is told it was made for. */
export function appToolDefinition(app: AgentMcpApp): Record<string, unknown> {
  return { name: app.tool, title: app.tool_title, inputSchema: { type: 'object' } }
}

/** OpenAlgo's tools that reach a connector, each naming it in `server`. */
const CONNECTOR_TOOLS = new Set(['call_mcp_tool', 'request_mcp_action', 'list_mcp_tools'])

/** The engines' own web tools and OpenAlgo's, lower-cased. */
const WEB_TOOLS = new Set(['web_search', 'websearch', 'web_fetch', 'webfetch'])

const SKILL_TOOLS = new Set(['get_skill_instructions', 'get_skill_reference'])

function stringArg(tool: ToolCall, key: string): string | null {
  const value = tool.args?.[key]
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

/** The connector a step reached, by key, or null for a step that reached none. */
export function connectorOf(tool: ToolCall): string | null {
  return CONNECTOR_TOOLS.has(tool.name) ? stringArg(tool, 'server') : null
}

/** What one chat used, by kind, each name once in first-use order. */
export interface UsedInChat {
  /** Connector keys, with the title a view named it by where one did. */
  connectors: Array<{ key: string; title: string | null }>
  skills: string[]
  web: boolean
}

/**
 * What a chat's own steps used: the connectors its calls reached, the skills
 * it read and whether it searched or read the web. A step that failed or ran
 * nothing used nothing.
 *
 * @param turns - Each turn's tool calls, in order.
 */
export function usedInChat(turns: ReadonlyArray<readonly ToolCall[]>): UsedInChat {
  const connectors = new Map<string, string | null>()
  const skills = new Set<string>()
  let web = false
  for (const tools of turns) {
    for (const tool of tools) {
      if (tool.ok !== true) continue
      const server = connectorOf(tool)
      if (server) {
        const title = tool.app?.server === server ? tool.app.server_title : null
        if (!connectors.has(server) || (title && !connectors.get(server))) {
          connectors.set(server, title)
        }
        continue
      }
      if (SKILL_TOOLS.has(tool.name)) {
        const skill = stringArg(tool, 'skill_name')
        if (skill) skills.add(skill)
        continue
      }
      if (WEB_TOOLS.has(tool.name.toLowerCase())) web = true
    }
  }
  return {
    connectors: [...connectors].map(([key, title]) => ({ key, title })),
    skills: [...skills],
    web,
  }
}

/** Whether a chat used anything worth listing. */
export function usedAnything(used: UsedInChat): boolean {
  return used.connectors.length > 0 || used.skills.length > 0 || used.web
}

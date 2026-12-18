import type { AgentMcpApp, ToolCall } from '@/api/agent'
import { connectorOf } from './mcpApps/app'
import { stillDrawing, viewChains, viewKey } from './mcpApps/chains'

type StepTool = Pick<ToolCall, 'name' | 'args'>

/** What a call made before the model had the tool's schema shows as. */
export const LOADED_STEP_LABEL = "Loaded the tool's details"

/**
 * Whether a finished call only loaded the tool's schema: nothing ran, the model
 * now has the details and calls it again. Neutral, never a failure.
 *
 * @param tool - The call's outcome fields.
 */
export function isLoadedStep(tool: Pick<ToolCall, 'ok' | 'loaded'>): boolean {
  return tool.ok === false && tool.loaded === true
}

/** What a call the engine had no tool by that name for shows as. */
export const MISNAMED_STEP_LABEL = "Looked up the tool's name"

/**
 * Whether a finished call named a tool the engine does not have, and the
 * engine refused it with exactly its own answer: nothing ran, and the model
 * calls the tool again by its full name. Neutral, never a failure.
 *
 * @param tool - The call's outcome fields.
 */
export function isMisnamedStep(tool: Pick<ToolCall, 'ok' | 'misnamed'>): boolean {
  return tool.ok === false && tool.misnamed === true
}

/** What a step whose approval the trader declined, or that expired, says for its status. */
export const DECLINED_STEP_STATUS = 'Not approved'

/**
 * Whether a finished call ran nothing because the trader declined it, it
 * expired, or the turn moved on while it waited. The trader's choice, never a
 * failure: the card says what happened.
 *
 * @param tool - The call's outcome fields.
 */
export function isDeclinedStep(tool: Pick<ToolCall, 'ok' | 'declined'>): boolean {
  return tool.ok === false && tool.declined === true
}

/** Tools whose own names read badly, by the name each engine gives them. */
const STEP_WORDS: Record<string, string> = {
  web_search: 'Search the web',
  websearch: 'Search the web',
  web_fetch: 'Open a web page',
  webfetch: 'Open a web page',
  fetch: 'Open a web page',
  open_url: 'Open a web page',
  ask_trader: 'Ask you',
  memory_update: 'Update its memory',
  memory_search: 'Search its memory',
  profile_update: 'Change its name',
  run_command: 'Run a command',
}

/** The OpenAlgo tools that reach a connector; the step is the connector tool they name. */
const CONNECTOR_TOOLS = new Set(['call_mcp_tool', 'request_mcp_action'])

/** The most step names a run's summary lists before it counts the rest. */
const MAX_RUN_NAMES = 3

function sentence(words: string): string {
  const flat = words.replace(/\s+/g, ' ').trim()
  return flat ? flat.charAt(0).toUpperCase() + flat.slice(1) : flat
}

function stringArg(args: ToolCall['args'], key: string): string | null {
  const value = args?.[key]
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

/**
 * Turn a tool's registered name into an instruction a person reads.
 *
 * `cm_get_equity_stocks` becomes `Cm get equity stocks` and `getQuotes`
 * becomes `Get quotes`. An engine's `mcp__<server>__` prefix is dropped,
 * because the server is not what the step did.
 *
 * @param name - The tool's registered name.
 * @returns The words, or `Use a tool` when the name has none.
 */
export function humanizeToolName(name: string): string {
  if (/\s/.test(name.trim())) return name.trim()
  const bare = name.replace(/^mcp__.+?__(?=.)/, '')
  const known = STEP_WORDS[bare.toLowerCase()]
  if (known) return known
  const words = bare
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_\-.:]+/g, ' ')
    .toLowerCase()
  return sentence(words) || 'Use a tool'
}

/**
 * The step a tool call took, in plain words.
 *
 * A connector call is labelled by the connector tool it ran, so eight reads of
 * one long answer read as `Cm get equity stocks ×8` in a run's summary, not as
 * eight calls to the same OpenAlgo tool.
 *
 * @param tool - The call's name and arguments.
 * @returns The label.
 */
export function toolStepLabel(tool: StepTool): string {
  if (CONNECTOR_TOOLS.has(tool.name)) {
    const inner = stringArg(tool.args, 'tool')
    return inner ? humanizeToolName(inner) : 'Use a tool'
  }
  if (tool.name === 'list_mcp_tools') return "Check a connector's tools"
  if (tool.name === 'describe_tools') return 'Look up tools'
  return humanizeToolName(tool.name)
}

/**
 * The tool a step ran, as its own name: the connector and its tool for a
 * connector call, the registered name otherwise.
 *
 * @param tool - The call's name and arguments.
 * @returns The name to show under Tool in a step's details.
 */
export function toolStepName(tool: StepTool): string {
  const server = stringArg(tool.args, 'server')
  const inner = stringArg(tool.args, 'tool')
  if (CONNECTOR_TOOLS.has(tool.name) && server && inner) return `${server} · ${inner}`
  return tool.name
}

/**
 * Sum up a run of finished steps on one line.
 *
 * Repeats are counted, not listed: `5 steps · Cm get equity stocks ×4, Get
 * quotes`. After three names the rest are counted as `+2 more`.
 *
 * @param tools - The run's calls, in order.
 * @returns The summary.
 */
export function describeRun(tools: readonly StepTool[]): string {
  const counts = new Map<string, number>()
  for (const tool of tools) {
    const label = toolStepLabel(tool)
    counts.set(label, (counts.get(label) ?? 0) + 1)
  }
  const names = [...counts].map(([label, count]) => (count > 1 ? `${label} ×${count}` : label))
  const shown = names.slice(0, MAX_RUN_NAMES).join(', ')
  const rest = names.length > MAX_RUN_NAMES ? ` +${names.length - MAX_RUN_NAMES} more` : ''
  return `${tools.length} steps · ${shown}${rest}`
}

/**
 * Consecutive finished calls fold into one run; every other call stands alone.
 * A call that showed its connector's own view is that view, with the finished
 * calls to the same connector just before it as one line above it. Calls that
 * draw one view in steps show as its last drawing, and as one `drawing` line
 * while the model is still at it.
 */
export type ToolStepItem =
  | { kind: 'step'; tool: ToolCall }
  | { kind: 'run'; id: string; tools: ToolCall[] }
  | { kind: 'app'; tool: ToolCall; app: AgentMcpApp; used: ToolCall[] }
  | { kind: 'drawing'; id: string; connector: string; step: number; tools: ToolCall[] }

/**
 * The line a view shows while the model is still drawing it: `Drawing in Excalidraw, step 2`.
 *
 * @param connector - The connector's name.
 * @param step - How many drawing calls it has made, the running one included.
 */
export function describeDrawing(connector: string, step: number): string {
  return step > 1 ? `Drawing in ${connector}, step ${step}` : `Drawing in ${connector}`
}

/**
 * The line over a view for the calls it followed: `Used Excalidraw: Read me`.
 *
 * @param connector - The connector's name.
 * @param tools - The calls, in order.
 */
export function describeUsed(connector: string, tools: readonly StepTool[]): string {
  const labels = [...new Set(tools.map(toolStepLabel))]
  const shown = labels.slice(0, MAX_RUN_NAMES).join(', ')
  const rest = labels.length > MAX_RUN_NAMES ? ` +${labels.length - MAX_RUN_NAMES} more` : ''
  return `Used ${connector}: ${shown}${rest}`
}

/**
 * Group a turn's calls the way the chat shows them.
 *
 * Two or more calls in a row that succeeded become one run. A call that failed
 * or has not finished stays on its own, so it is never hidden behind a summary.
 * A call with its connector's view takes the calls to that connector just
 * before it. Of a chain of calls drawing one view (`viewChains`), only the last
 * shows its view, with the earlier ones on its line; while the turn streams and
 * the model has not moved on from the chain, it shows as one `drawing` line.
 *
 * @param tools - The turn's calls, in dispatch order.
 * @param live - Whether the turn streams.
 * @param textLength - The answer's length so far, in UTF-16 code units.
 * @returns The items, in the same order.
 */
export function groupToolSteps(
  tools: readonly ToolCall[],
  live = false,
  textLength = 0
): ToolStepItem[] {
  const items: ToolStepItem[] = []
  const chains = viewChains(tools)
  let run: ToolCall[] = []
  const flush = () => {
    if (run.length > 1) items.push({ kind: 'run', id: `run:${run[0].id}`, tools: run })
    else for (const tool of run) items.push({ kind: 'step', tool })
    run = []
  }
  for (const [index, tool] of tools.entries()) {
    const links = chains.get(index)?.links
    if (links && links[links.length - 1] !== index) {
      run.push(tool)
      continue
    }
    if (links && tool.app && stillDrawing(tools, index, live, textLength)) {
      const server = tool.app.server
      let cut = run.length
      while (cut > 0 && connectorOf(run[cut - 1]) === server) cut -= 1
      const drawn = [...run.slice(cut), ...tools.slice(index)]
      run = run.slice(0, cut)
      flush()
      const key = viewKey(tool)
      const running = tools
        .slice(index + 1)
        .filter((later) => later.ok === undefined && viewKey(later) === key).length
      items.push({
        kind: 'drawing',
        id: `drawing:${drawn[0].id}`,
        connector: tool.app.server_title,
        step: links.length + running,
        tools: drawn,
      })
      return items
    }
    if (tool.ok === true && tool.app) {
      const server = tool.app.server
      let cut = run.length
      while (cut > 0 && connectorOf(run[cut - 1]) === server) cut -= 1
      const used = run.slice(cut)
      run = run.slice(0, cut)
      flush()
      items.push({ kind: 'app', tool, app: tool.app, used })
      continue
    }
    if (tool.ok === true) {
      run.push(tool)
      continue
    }
    flush()
    items.push({ kind: 'step', tool })
  }
  flush()
  return items
}

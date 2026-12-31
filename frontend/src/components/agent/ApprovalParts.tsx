import {
  ROUTINE_CODE_TOOL,
  ROUTINE_DELETE_TOOL,
  ROUTINE_RESUME_TOOL,
} from '@/lib/agent/automations'
import { isSaveTool } from '@/lib/agent/saves'
import { CommandRequest } from './CommandRequest'
import { McpActionRequest } from './McpActionRequest'
import {
  RoutineCodeRequest,
  RoutineDeleteRequest,
  RoutineResumeRequest,
} from './RoutineCodeRequest'
import { SaveRequest } from './SaveRequest'

/** One call awaiting a decision: the tool name and its arguments, already redacted by the server. */
export function RequestedCall({ tool, args }: { tool: string; args: Record<string, unknown> }) {
  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">{tool}</p>
      <pre className="mt-1 max-h-40 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
        {JSON.stringify(args, null, 2)}
      </pre>
    </li>
  )
}

/**
 * A call missing a required argument would be approved as an order with no
 * symbol or quantity, and refused by the tool only after the approval. The
 * server names what is missing from the tool's own signature, so a tool that
 * takes no arguments at all (cancel every order, close every position) is not
 * mistaken for one whose details were lost.
 */
export function MissingDetails({ missing }: { missing: readonly string[] }) {
  if (missing.length === 0) return null
  return (
    <p className="text-xs text-amber-900 dark:text-amber-200">
      Some details did not arrive ({missing.join(', ')}), so this cannot be approved. Reject it and
      ask again.
    </p>
  )
}

const OWN_HEADLINE_TOOLS: ReadonlySet<string> = new Set([
  ROUTINE_CODE_TOOL,
  ROUTINE_RESUME_TOOL,
  ROUTINE_DELETE_TOOL,
])

/** Whether a call's card says what it does in its own headline, so no summary goes above it. */
export function drawsOwnHeadline(tool: string): boolean {
  return OWN_HEADLINE_TOOLS.has(tool) || isSaveTool(tool)
}

interface ParkedCallProps {
  tool: string
  args: Record<string, unknown>
  missing: readonly string[]
  /** A call to a connector, shown as the exact arguments that would leave this machine. */
  connector: boolean
  /** A command for this computer, shown whole with its folder. */
  command?: boolean
}

/**
 * One call waiting on the trader, drawn the same wherever it is answered, so
 * what they approve is what they read: a routine's whole code, a resume, a
 * delete, a save, a connector call, else the call and its arguments.
 */
export function ParkedCall({ tool, args, missing, connector, command }: ParkedCallProps) {
  if (connector) return <McpActionRequest args={args} />
  if (command) return <CommandRequest args={args} />
  if (tool === ROUTINE_CODE_TOOL) return <RoutineCodeRequest args={args} missing={missing} />
  if (tool === ROUTINE_RESUME_TOOL) return <RoutineResumeRequest args={args} missing={missing} />
  if (tool === ROUTINE_DELETE_TOOL) return <RoutineDeleteRequest args={args} missing={missing} />
  if (isSaveTool(tool)) return <SaveRequest tool={tool} args={args} missing={missing} />
  return <RequestedCall tool={tool} args={args} />
}

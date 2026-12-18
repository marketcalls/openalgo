/**
 * The tool calls a turn made, as steps.
 *
 * Calls that succeeded in a row fold into one pill that says how many steps
 * there were and what they were: `5 steps · Cm get equity stocks ×4, Get
 * quotes`. A call that failed or is still running stands on its own, so it is
 * never hidden behind a summary. Each step opens to its status, the tool it
 * ran, its input and its result. A call made before the model had the tool's
 * schema only loaded that schema: it stands on its own too, grey, not failed.
 *
 * A turn can make dozens of calls with large results while tokens stream in at
 * frame rate, so a step's details are built only once it is opened, a result is
 * capped before it is drawn, and a step that did not change skips its render.
 *
 * Nothing here is trusted as markup. Every value is rendered as text, so a tool
 * result carrying HTML or a prompt-injection payload is displayed rather than
 * interpreted. The media a connector's answer carried shows under its result,
 * loaded from this server (`MediaItems`). A call that showed its connector's
 * own view is that view's card (`McpAppCard`), under one line for the calls to
 * the same connector before it.
 */

import { BookOpen, Check, ChevronRight, Circle, Loader2, Search, X } from 'lucide-react'
import { memo, useMemo, useState } from 'react'
import type { AgentMcpApp, ToolCall } from '@/api/agent'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import {
  DECLINED_STEP_STATUS,
  describeDrawing,
  describeRun,
  describeUsed,
  groupToolSteps,
  isDeclinedStep,
  isLoadedStep,
  isMisnamedStep,
  LOADED_STEP_LABEL,
  MISNAMED_STEP_LABEL,
  toolStepLabel,
  toolStepName,
} from '@/lib/agent/toolStepLabel'
import { useViewHost } from '@/lib/agent/viewScope'
import { cn } from '@/lib/utils'
import { MediaItems } from './MediaItems'
import { McpAppCard } from './mcpApps/McpAppCard'

/** Rows beyond this are not drawn: a step shows a result, it is not a report. */
const MAX_TABLE_ROWS = 25

/** Columns beyond this make a table unreadable, so the result stays text. */
const MAX_TABLE_COLUMNS = 10

/** Characters of input or result drawn in an open step. */
const MAX_TEXT_CHARS = 20_000

const PILL =
  'flex min-w-0 max-w-full items-center gap-2 rounded-full border border-border bg-card px-3 py-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-muted'

const BOX =
  'max-h-64 overflow-auto rounded-lg bg-muted/60 p-2.5 font-mono text-xs whitespace-pre-wrap break-words text-foreground'

function formatDuration(duration: number | null | undefined): string {
  if (typeof duration !== 'number' || !Number.isFinite(duration) || duration < 0) return ''
  if (duration < 1) return `${Math.round(duration * 1000)} ms`
  return `${duration.toFixed(duration < 10 ? 2 : 1)} s`
}

/**
 * Any value as text, without ever throwing into a render.
 *
 * A circular structure assembled client side would otherwise take the whole
 * message down, and a stack trace instead of an answer is the worse outcome.
 */
function asText(value: unknown): string {
  if (typeof value === 'string') return value
  try {
    const text = JSON.stringify(value, null, 2)
    return typeof text === 'string' ? text : String(value)
  } catch {
    return String(value)
  }
}

function cellText(value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return asText(value)
}

type ResultRow = Record<string, unknown>

function isPlainRow(value: unknown): value is ResultRow {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * The rows in a result, when it has them: an array of objects, or the
 * platform's envelope of one array under `data`.
 */
function asRows(result: unknown): ResultRow[] | null {
  const data = isPlainRow(result) ? result.data : undefined
  const candidate = Array.isArray(result) ? result : Array.isArray(data) ? data : null
  if (!candidate || candidate.length === 0 || !candidate.every(isPlainRow)) return null
  return columnsOf(candidate).length > MAX_TABLE_COLUMNS ? null : candidate
}

/** In first-seen order, which is the order the tool chose. */
function columnsOf(rows: readonly ResultRow[]): string[] {
  const columns = new Set<string>()
  for (const row of rows.slice(0, MAX_TABLE_ROWS)) {
    for (const key of Object.keys(row)) columns.add(key)
  }
  return [...columns]
}

function ResultTable({ rows }: { rows: readonly ResultRow[] }) {
  const columns = columnsOf(rows)
  const shown = rows.slice(0, MAX_TABLE_ROWS)
  return (
    <div className="max-h-64 overflow-auto rounded-lg border border-border">
      <Table className="text-xs">
        <TableHeader>
          <TableRow className="bg-muted/50">
            {columns.map((column) => (
              <TableHead key={column} className="h-8 px-2 text-[11px] font-medium">
                {column}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {shown.map((row, index) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a finished tool result is never reordered, filtered or edited and its rows hold no state, so a row's position is its identity
            <TableRow key={`${index}-${cellText(row[columns[0]])}`}>
              {columns.map((column) => (
                <TableCell key={column} className="px-2 py-1 text-[11px]">
                  {cellText(row[column])}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length > shown.length && (
        <p className="border-t border-border px-2 py-1 text-[11px] text-muted-foreground">
          Showing {shown.length} of {rows.length} rows.
        </p>
      )}
    </div>
  )
}

function TextBox({ text }: { text: string }) {
  const clipped = text.length > MAX_TEXT_CHARS
  return (
    <>
      <pre dir="ltr" className={BOX}>
        {clipped ? text.slice(0, MAX_TEXT_CHARS) : text}
      </pre>
      {clipped && (
        <p className="mt-1 text-[11px] text-muted-foreground">
          Showing the first {MAX_TEXT_CHARS.toLocaleString('en-US')} of{' '}
          {text.length.toLocaleString('en-US')} characters.
        </p>
      )}
    </>
  )
}

/** The label of a call that ran nothing and is not a failure, or null for any other call. */
function neutralLabel(tool: ToolCall): string | null {
  if (isLoadedStep(tool)) return LOADED_STEP_LABEL
  if (isMisnamedStep(tool)) return MISNAMED_STEP_LABEL
  return null
}

/** A call that ran nothing and did not fail: neutral, whatever its `ok`. */
function ranNothing(tool: ToolCall): boolean {
  return neutralLabel(tool) !== null || isDeclinedStep(tool)
}

function stepStatus(tool: ToolCall, live: boolean): string {
  if (tool.ok === undefined) return live ? 'Running' : 'No result'
  if (isDeclinedStep(tool)) return DECLINED_STEP_STATUS
  if (neutralLabel(tool) !== null) return 'Nothing ran'
  return tool.ok ? 'Completed' : 'Failed'
}

function StatusIcon({ tool, live }: { tool: ToolCall; live: boolean }) {
  if (isLoadedStep(tool)) return <BookOpen className="h-3.5 w-3.5" aria-hidden />
  if (isMisnamedStep(tool)) return <Search className="h-3.5 w-3.5" aria-hidden />
  if (isDeclinedStep(tool)) return <Circle className="h-3.5 w-3.5" aria-hidden />
  if (tool.ok === undefined) {
    return live ? (
      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
    ) : (
      <Circle className="h-3.5 w-3.5" aria-hidden />
    )
  }
  if (tool.ok) {
    return <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-500" aria-hidden />
  }
  return <X className="h-3.5 w-3.5" aria-hidden />
}

function statusLine(tool: ToolCall, live: boolean): string {
  const status = stepStatus(tool, live)
  const duration = tool.ok === undefined || ranNothing(tool) ? '' : formatDuration(tool.duration)
  return duration ? `${status} in ${duration}` : status
}

function noResultText(tool: ToolCall, live: boolean): string {
  if (tool.ok !== undefined) return 'No output was recorded for this call.'
  return live ? 'Waiting for the tool to finish.' : 'No result'
}

function stepLabel(tool: ToolCall): string {
  return neutralLabel(tool) ?? toolStepLabel(tool)
}

function failedStep(tool: ToolCall): boolean {
  return tool.ok === false && !ranNothing(tool)
}

function StepResult({ tool, live }: StepProps) {
  const rows = tool.ok === false ? null : asRows(tool.result)
  if (rows) return <ResultTable rows={rows} />
  if (tool.result === undefined || tool.result === null) {
    return <p className="text-xs">{noResultText(tool, live)}</p>
  }
  return <TextBox text={asText(tool.result)} />
}

function StepDetails({ tool, label, live }: StepProps & { label: string }) {
  const name = toolStepName(tool)
  return (
    <div className="space-y-3 border-t border-border p-3 text-muted-foreground">
      <div className={cn('text-[11px] font-medium', failedStep(tool) && 'text-destructive')}>
        {statusLine(tool, live)}
      </div>
      {name !== label && (
        <div>
          <div className="mb-1 text-[11px] font-medium">Tool</div>
          <p dir="ltr" className="break-words font-mono text-xs text-foreground">
            {name}
          </p>
        </div>
      )}
      <div>
        <div className="mb-1 text-[11px] font-medium">Input</div>
        <TextBox text={asText(tool.args ?? {})} />
      </div>
      <div>
        <div className="mb-1 text-[11px] font-medium">Result</div>
        <StepResult tool={tool} live={live} />
      </div>
      {tool.media && tool.media.length > 0 && (
        <div>
          <div className="mb-1 text-[11px] font-medium">Media</div>
          <MediaItems items={tool.media} compact />
        </div>
      )}
    </div>
  )
}

interface StepProps {
  tool: ToolCall
  live: boolean
}

/**
 * The stream copies each call object on every flush but keeps its `args`,
 * `result` and `media`, so these fields are what tell a changed step from a
 * re-sent one.
 */
function sameStep(a: StepProps, b: StepProps): boolean {
  return (
    a.live === b.live &&
    a.tool.id === b.tool.id &&
    a.tool.name === b.tool.name &&
    a.tool.ok === b.tool.ok &&
    a.tool.misnamed === b.tool.misnamed &&
    a.tool.declined === b.tool.declined &&
    a.tool.loaded === b.tool.loaded &&
    a.tool.duration === b.tool.duration &&
    a.tool.args === b.tool.args &&
    a.tool.result === b.tool.result &&
    a.tool.media === b.tool.media &&
    a.tool.app === b.tool.app
  )
}

const ToolStep = memo(function ToolStep({ tool, live }: StepProps) {
  const [open, setOpen] = useState(false)
  const label = stepLabel(tool)
  const status = stepStatus(tool, live)
  const failed = failedStep(tool)
  return (
    <div
      className={cn(
        'w-fit max-w-full rounded-xl border border-border bg-card text-[13px]',
        open && 'w-[min(38rem,100%)]'
      )}
      data-testid="tool-step"
    >
      <button
        type="button"
        onClick={() => setOpen((was) => !was)}
        aria-expanded={open}
        aria-label={`${label} · ${status} · Tool details`}
        className={cn(
          'flex min-h-8 w-full items-center gap-2 rounded-xl px-3 py-1.5 text-left hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
          failed ? 'text-destructive' : 'text-muted-foreground'
        )}
      >
        <span className="shrink-0">
          <StatusIcon tool={tool} live={live} />
        </span>
        <span className="min-w-0 max-w-[30rem] truncate font-medium leading-5">{label}</span>
        <ChevronRight
          className={cn('ml-auto h-3.5 w-3.5 shrink-0 transition-transform', open && 'rotate-90')}
          aria-hidden
        />
      </button>
      {open && <StepDetails tool={tool} label={label} live={live} />}
    </div>
  )
}, sameStep)

interface RunProps {
  tools: readonly ToolCall[]
  /** The connector whose view these calls led to: the line reads `Used <connector>: ...`. */
  connector?: string
}

function sameRun(a: RunProps, b: RunProps): boolean {
  return (
    a.connector === b.connector &&
    a.tools.length === b.tools.length &&
    a.tools.every((tool, index) =>
      sameStep({ tool, live: false }, { tool: b.tools[index], live: false })
    )
  )
}

const ToolRun = memo(function ToolRun({ tools, connector }: RunProps) {
  const [open, setOpen] = useState(false)
  const summary = useMemo(
    () => (connector === undefined ? describeRun(tools) : describeUsed(connector, tools)),
    [connector, tools]
  )
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      <button
        type="button"
        onClick={() => setOpen((was) => !was)}
        aria-expanded={open}
        title={open ? undefined : 'Show every step'}
        className={PILL}
      >
        {open ? (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 rotate-90" aria-hidden />
        ) : (
          <Check
            className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-500"
            aria-hidden
          />
        )}
        <span className="min-w-0 max-w-[480px] truncate font-medium leading-5">{summary}</span>
        {!open && <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden />}
      </button>
      {open && tools.map((tool) => <ToolStep key={tool.id} tool={tool} live={false} />)}
    </div>
  )
}, sameRun)

/** The one line a view shows while the model is still drawing it. */
function DrawingLine({ connector, step }: { connector: string; step: number }) {
  return (
    <output className={PILL}>
      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
      <span className="min-w-0 max-w-[480px] truncate font-medium leading-5">
        {describeDrawing(connector, step)}
      </span>
    </output>
  )
}

/**
 * A call's connector view, in place of its step, with the calls to the same
 * connector before it on one line. Where there is no chat to keep the view in,
 * the calls show as steps.
 */
function AppItem({ tool, app, used }: { tool: ToolCall; app: AgentMcpApp; used: ToolCall[] }) {
  const { conversationId } = useViewHost()
  if (conversationId === null) return <ToolRun tools={[...used, tool]} />
  return (
    <>
      {used.length > 0 && <ToolRun tools={used} connector={app.server_title} />}
      <McpAppCard app={app} />
    </>
  )
}

export interface McpAppCardsProps {
  /** In dispatch order. */
  tools: readonly ToolCall[]
  /** True while the turn streams. */
  live?: boolean
  /** The answer's length so far, in UTF-16 code units. */
  textLength?: number
}

/**
 * The turn's connector views alone, each under its line of the calls before
 * it, for a chat whose tool steps are hidden.
 *
 * @param tools - The turn's calls, in dispatch order.
 * @param live - Whether the turn streams.
 * @param textLength - The answer's length so far.
 */
export function McpAppCards({ tools, live = false, textLength = 0 }: McpAppCardsProps) {
  const { conversationId } = useViewHost()
  const views = useMemo(
    () =>
      groupToolSteps(tools, live, textLength).filter(
        (item) => item.kind === 'app' || item.kind === 'drawing'
      ),
    [tools, live, textLength]
  )
  if (conversationId === null || views.length === 0) return null
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      {views.map((item) =>
        item.kind === 'app' ? (
          <AppItem key={item.tool.id} tool={item.tool} app={item.app} used={item.used} />
        ) : item.kind === 'drawing' ? (
          <DrawingLine key={item.id} connector={item.connector} step={item.step} />
        ) : null
      )}
    </div>
  )
}

export interface ToolTimelineProps {
  /** In dispatch order. A call with no `ok` has not finished. */
  tools: readonly ToolCall[]
  /** True while the turn streams, when an unfinished call is still running. */
  live?: boolean
  /** The answer's length so far, in UTF-16 code units. */
  textLength?: number
  className?: string
}

/**
 * The turn's tool calls as steps, with finished runs folded.
 *
 * @param tools - In dispatch order.
 * @param live - Whether the turn is still streaming.
 * @param textLength - The answer's length so far.
 */
export function ToolTimeline({
  tools,
  live = false,
  textLength = 0,
  className,
}: ToolTimelineProps) {
  const items = useMemo(() => groupToolSteps(tools, live, textLength), [tools, live, textLength])
  if (items.length === 0) return null
  return (
    <div className={cn('flex min-w-0 flex-col items-start gap-1', className)}>
      {items.map((item) => {
        if (item.kind === 'run') return <ToolRun key={item.id} tools={item.tools} />
        if (item.kind === 'drawing') {
          return <DrawingLine key={item.id} connector={item.connector} step={item.step} />
        }
        if (item.kind === 'app') {
          return <AppItem key={item.tool.id} tool={item.tool} app={item.app} used={item.used} />
        }
        return <ToolStep key={item.tool.id} tool={item.tool} live={live} />
      })}
    </div>
  )
}

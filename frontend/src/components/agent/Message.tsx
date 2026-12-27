/**
 * One turn in the agent conversation.
 *
 * A user turn is a right-aligned bubble, because it is a short thing the
 * operator said and the shape is what makes a thread readable at a glance. An
 * assistant turn renders inline with no bubble: the answer is the page rather
 * than a card sitting on it, and wrapping a three-hundred-line strategy in a
 * chat bubble makes it look like an attachment instead of the artifact it is.
 *
 * Security, and neither of these is optional
 * ------------------------------------------
 *
 * The model is untrusted input. It reads tool output, symbol names and broker
 * rejection text, any of which can carry someone else's instructions, so what
 * it emits is rendered and never interpreted:
 *
 * - **`skipHtml`, and no `rehype-raw`.** Raw HTML is never parsed into
 *   elements, so there is no allowlist to get subtly wrong. `rehype-sanitize`
 *   is deliberately absent too: nothing is being sanitised because nothing is
 *   being parsed.
 * - **`img: () => null`.** Markdown images are blocked outright, not just raw
 *   `<img>` tags. An image URL is an exfiltration channel: a model steered by
 *   injected content embeds a secret in a URL and the browser fetches it to
 *   the attacker's host without anybody clicking anything. This module feeds
 *   tool output back into the context, so it is exposed to exactly that. The
 *   images and videos a connector made are shown by `MediaItems` instead, from
 *   this server only, and never from an address in the model's text.
 *
 * Streaming, and why the fence matters
 * ------------------------------------
 *
 * A code artifact is not re-highlighted per token. While its fence is still
 * open the block renders as plain monospace text, and CodeMirror mounts only
 * once the block closes. Highlighting a half-written file on every token is
 * wasted work and it visibly flickers, so the message is split at the start of
 * the unterminated fence: everything before it is finished markdown, and the
 * tail is the artifact still being written.
 *
 * Visualizations, and why they are not simply appended
 * ----------------------------------------------------
 *
 * A turn can draw more than once, and the answer usually reads as "here is the
 * chart, and here is what it says". Each entry of `message.viz` records how
 * much prose had been written when it arrived, so the prose is cut at those
 * offsets and the blocks go back where the model drew them. Stacking every
 * chart after the answer would put the third one's commentary above it.
 *
 * The cut is taken inside the finished markdown only. An anchor past the start
 * of an open fence is clamped to it, so a chart that landed while a code block
 * was still being written appears just before that block rather than splitting
 * it in half and leaving markdown to parse two unterminated fences.
 *
 * An engine's approval card is placed the same way, because the engine keeps
 * writing in the same turn once the call is decided.
 */

import { ChevronRight, Clock, Eye, type LucideIcon, Repeat2 } from 'lucide-react'
import { type ComponentProps, Fragment, memo, useCallback, useMemo, useState } from 'react'
import Markdown, { type Components, type ExtraProps } from 'react-markdown'
import { Link } from 'react-router'
import remarkGfm from 'remark-gfm'
import type { ConfirmRequirement, MessageOrigin } from '@/api/agent'
import { isMcpActionRequirement } from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import type { AgentEngineRequest } from '@/lib/agent/engineRequests'
import { failedActions } from '@/lib/agent/failedActions'
import { istTime } from '@/lib/agent/istTime'
import { BUILTIN_LOOK } from '@/lib/agent/mascot/look'
import { turnMedia } from '@/lib/agent/media'
import { CODE_OUTPUT, openingParts } from '@/lib/agent/openings'
import type { AgentReport } from '@/lib/agent/reports'
import type { AgentMessage } from '@/lib/agent/useAgentStream'
import { userBubbleStyle } from '@/lib/agent/userBubble'
import type { AgentVizItem } from '@/lib/agent/viz'
import { cn } from '@/lib/utils'
import {
  AnswerCell,
  AnswerHeaderCell,
  AnswerLinks,
  AnswerTable,
  AnswerTableBody,
  AnswerTableHead,
  AnswerTableRow,
} from './AnswerTable'
import { MissingDetails, ParkedCall } from './ApprovalParts'
import { AttachmentChip } from './AttachmentChip'
import { CodeArtifact } from './CodeArtifact'
import { CompactionDivider, EngineCompactionNote } from './CompactionNote'
import { EngineRequestCard } from './EngineRequestCard'
import { MediaItems } from './MediaItems'
import { MessageActions } from './MessageActions'
import { MessageEditor } from './MessageEditor'
import { ExactTimeLine, useExactTime } from './MessageTime'
import { QuestionCard } from './QuestionCard'
import { McpAppCards, ToolTimeline } from './ToolTimeline'
import { TurnStatusLine } from './TurnStatusLine'
import { UsageBadge } from './UsageBadge'
import { VizBlock } from './viz/VizBlock'

// ---------------------------------------------------------------------------
// Markdown
// ---------------------------------------------------------------------------

function CodeRenderer({ className, children }: ComponentProps<'code'> & ExtraProps) {
  const text = String(children ?? '')
  const language = /language-([\w+#-]+)/.exec(className ?? '')?.[1] ?? null
  // react-markdown routes fenced blocks and inline spans through the same
  // component. A fence carries a language class, or, with no info string, at
  // least one newline; an inline span has neither.
  const isBlock = language !== null || text.includes('\n')

  if (!isBlock) {
    return (
      <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
        {children}
      </code>
    )
  }
  return <CodeArtifact code={text.replace(/\n$/, '')} language={language} />
}

const OPENING_ICONS: Record<MessageOrigin, LucideIcon> = {
  check_back: Clock,
  code_run: Repeat2,
  routine: Repeat2,
  watch: Eye,
}

const MARKDOWN_COMPONENTS: Components = {
  // See the module docstring. Blocking markdown images, not only raw <img>,
  // is what closes the exfiltration channel; do not soften this to a filter.
  img: () => null,
  // The artifact is a block element and cannot legally live inside a <pre>,
  // so the <pre> is unwrapped and the code component renders the whole thing.
  pre: ({ children }) => <>{children}</>,
  code: CodeRenderer,
  a: ({ children, href }) => (
    <a
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className="text-primary underline underline-offset-2 hover:no-underline"
    >
      {children}
    </a>
  ),
  table: AnswerTable,
  thead: AnswerTableHead,
  tbody: AnswerTableBody,
  tr: AnswerTableRow,
  th: AnswerHeaderCell,
  td: AnswerCell,
}

const PROSE_CLASSES = cn(
  'text-sm leading-relaxed text-foreground break-words',
  '[&>*:first-child]:mt-0 [&>*:last-child]:mb-0',
  '[&_p]:my-3',
  '[&_ul]:my-3 [&_ul]:list-disc [&_ul]:pl-5',
  '[&_ol]:my-3 [&_ol]:list-decimal [&_ol]:pl-5',
  '[&_li]:my-1',
  '[&_h1]:mt-5 [&_h1]:mb-2 [&_h1]:text-base [&_h1]:font-semibold',
  '[&_h2]:mt-5 [&_h2]:mb-2 [&_h2]:text-base [&_h2]:font-semibold',
  '[&_h3]:mt-4 [&_h3]:mb-2 [&_h3]:text-sm [&_h3]:font-semibold',
  '[&_h4]:mt-4 [&_h4]:mb-2 [&_h4]:text-sm [&_h4]:font-semibold',
  '[&_strong]:font-semibold [&_em]:italic',
  '[&_blockquote]:my-3 [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground',
  '[&_hr]:my-4 [&_hr]:border-border'
)

/**
 * Markdown prose, memoized on the text so a re-render that changed nothing else
 * does not re-parse the answer.
 */
const Prose = memo(function Prose({ text }: { text: string }) {
  if (!text) return null
  return (
    <div className={PROSE_CLASSES}>
      <AnswerLinks text={text}>
        <Markdown remarkPlugins={[remarkGfm]} skipHtml components={MARKDOWN_COMPONENTS}>
          {text}
        </Markdown>
      </AnswerLinks>
    </div>
  )
})

// ---------------------------------------------------------------------------
// Splitting a streaming answer at its open fence
// ---------------------------------------------------------------------------

interface FenceSplit {
  /** Everything up to the unterminated fence. Complete markdown. */
  closed: string
  /** The open fence's info string, or null when there is no open fence. */
  openLanguage: string | null
  /** The code written so far inside the open fence. */
  openCode: string
  hasOpenFence: boolean
}

const FENCE_LINE = /^ {0,3}(`{3,}|~{3,})(.*)$/

/**
 * Split a message at the start of a fence that has not closed yet.
 *
 * This is what keeps a streaming artifact out of the markdown parser until it
 * is finished. The prefix is stable, complete markdown that parses to the same
 * tree on every flush; the tail is the block still being written.
 *
 * @param text - The accumulated assistant prose.
 * @returns The finished prefix, and the open block if there is one.
 */
export function splitAtOpenFence(text: string): FenceSplit {
  const lines = text.split('\n')
  let fenceStart = -1
  let marker = ''

  for (let index = 0; index < lines.length; index += 1) {
    const match = FENCE_LINE.exec(lines[index])
    if (!match) continue
    if (fenceStart < 0) {
      fenceStart = index
      marker = match[1]
      continue
    }
    // A closer uses the same character, is at least as long, and names no
    // language. Anything else inside a fence is content, including a fence
    // drawn with the other character.
    const closes =
      match[1][0] === marker[0] && match[1].length >= marker.length && match[2].trim() === ''
    if (closes) {
      fenceStart = -1
      marker = ''
    }
  }

  if (fenceStart < 0) {
    return { closed: text, openLanguage: null, openCode: '', hasOpenFence: false }
  }

  const info = FENCE_LINE.exec(lines[fenceStart])?.[2] ?? ''
  const language = info.trim().split(/\s+/)[0] || null
  return {
    closed: lines.slice(0, fenceStart).join('\n'),
    openLanguage: language,
    openCode: lines.slice(fenceStart + 1).join('\n'),
    hasOpenFence: true,
  }
}

// ---------------------------------------------------------------------------
// Interleaving the visualizations and approval cards with the prose
// ---------------------------------------------------------------------------

interface TurnBlock {
  key: string
  at: number
  viz: AgentVizItem | null
  request: AgentEngineRequest | null
}

/** One prose run and the block that follows it, if any. */
interface TurnPart extends Omit<TurnBlock, 'at'> {
  /** Finished markdown. Empty when two blocks arrived with nothing between. */
  text: string
}

function blocksInArrivalOrder(
  viz: readonly AgentVizItem[],
  requests: readonly AgentEngineRequest[]
): TurnBlock[] {
  const blocks: TurnBlock[] = []
  let next = 0
  const takeRequestsBefore = (vizCount: number) => {
    while (next < requests.length && requests[next].vizBefore <= vizCount) {
      const request = requests[next]
      blocks.push({ key: `request-${next}`, at: request.at, viz: null, request })
      next += 1
    }
  }
  viz.forEach((item, index) => {
    takeRequestsBefore(index)
    blocks.push({ key: `viz-${index}`, at: item.at, viz: item, request: null })
  })
  takeRequestsBefore(Number.POSITIVE_INFINITY)
  return blocks
}

/**
 * The blocks with a bare cut wherever a tool step began inside the prose, so
 * what the bot said before a step and after it stand as two messages.
 */
function withStepCuts(blocks: TurnBlock[], steps: readonly number[], length: number): TurnBlock[] {
  const inside = [...new Set(steps)].filter((at) => at > 0 && at < length)
  if (inside.length === 0) return blocks
  const cuts = inside.map((at) => ({ key: `step-${at}`, at, viz: null, request: null }))
  return [...blocks, ...cuts].sort((a, b) => a.at - b.at)
}

/**
 * Cut the finished prose at each block's anchor.
 *
 * The anchors are non-decreasing because prose only grows, but they are read
 * off the wire, so each one is clamped forward to the previous cut and back to
 * the end of the finished markdown. That keeps the parts in order whatever the
 * offsets say, and keeps every cut outside an open code fence.
 *
 * @param prose - The finished markdown, before any unterminated fence.
 * @param viz - The turn's visualizations, in arrival order.
 * @param requests - The turn's engine requests, in arrival order.
 * @returns The parts, in render order. Each prose run keeps a stable key, so
 *   a flush that appended one token re-parses the tail and nothing else.
 */
export function splitTurn(
  prose: string,
  viz: readonly AgentVizItem[],
  requests: readonly AgentEngineRequest[] = [],
  steps: readonly number[] = []
): TurnPart[] {
  const blocks = withStepCuts(blocksInArrivalOrder(viz, requests), steps, prose.length)
  if (blocks.length === 0) {
    return prose ? [{ key: 'prose-0', text: prose, viz: null, request: null }] : []
  }

  const parts: TurnPart[] = []
  let cursor = 0
  for (const block of blocks) {
    const at = Math.min(Math.max(block.at, cursor), prose.length)
    parts.push({
      key: block.key,
      text: prose.slice(cursor, at),
      viz: block.viz,
      request: block.request,
    })
    cursor = at
  }

  const tail = prose.slice(cursor)
  if (tail) parts.push({ key: 'prose-tail', text: tail, viz: null, request: null })
  return parts
}

// ---------------------------------------------------------------------------
// Turn parts
// ---------------------------------------------------------------------------

function Reasoning({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  if (!text) return null

  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className="rounded-lg border border-border bg-muted/30"
    >
      <CollapsibleTrigger className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-muted-foreground transition-colors hover:bg-muted/60">
        <ChevronRight
          className={cn('h-3.5 w-3.5 shrink-0 transition-transform', open && 'rotate-90')}
          aria-hidden
        />
        Reasoning
      </CollapsibleTrigger>
      <CollapsibleContent>
        <p className="border-t border-border px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
          {text}
        </p>
      </CollapsibleContent>
    </Collapsible>
  )
}

const NOTICE_CLASSES: Record<string, string> = {
  info: 'border-border bg-muted/40 text-muted-foreground',
  warning:
    'border-amber-500/60 bg-amber-50 text-amber-900 dark:border-amber-600/60 dark:bg-amber-950/40 dark:text-amber-200',
  error:
    'border-red-500/60 bg-red-50 text-red-900 dark:border-red-600/60 dark:bg-red-950/40 dark:text-red-200',
}

function Notices({ notices }: { notices: AgentMessage['notices'] }) {
  if (notices.length === 0) return null
  return (
    <div className="space-y-1.5">
      {notices.map((notice, index) => (
        // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- notices are only ever appended (useAgentStream adds to the end), so a position never changes item, and the paragraph holds no state
        <p
          key={`${notice.level}-${index}-${notice.message.slice(0, 24)}`}
          className={cn(
            'rounded-md border px-2.5 py-1.5 text-xs leading-relaxed',
            NOTICE_CLASSES[notice.level] ?? NOTICE_CLASSES.info
          )}
        >
          {notice.message}
        </p>
      ))}
    </div>
  )
}

/**
 * The approval prompt for a run that paused on a mutating tool call.
 *
 * The stream ends on a confirm frame with no done frame, so without this the
 * run is parked with nothing able to release it. Approving here is only a
 * decision: the risk guard still runs inside the tool body afterwards, reads no
 * prompt, and can still refuse.
 */
function PendingConfirm({
  pending,
  onConfirm,
}: {
  pending: NonNullable<AgentMessage['pending']>
  onConfirm: (decisions: Record<string, boolean>) => void
}) {
  const decide = useCallback(
    (approved: boolean) => {
      const decisions: Record<string, boolean> = {}
      for (const requirement of pending.requirements) {
        decisions[requirement.id || requirement.tool_call_id] = approved
      }
      onConfirm(decisions)
    },
    [onConfirm, pending.requirements]
  )

  const missing = pending.requirements.flatMap(
    (requirement: ConfirmRequirement) => requirement.missing ?? []
  )
  const incomplete = missing.length > 0

  return (
    <div className="space-y-2 rounded-lg border border-amber-500/60 bg-amber-50 p-3 dark:border-amber-600/60 dark:bg-amber-950/40">
      <p className="text-xs font-medium text-amber-900 dark:text-amber-200">
        This turn is waiting for your approval.
      </p>
      <ul className="space-y-1">
        {pending.requirements.map((requirement: ConfirmRequirement) => (
          <ParkedCall
            key={requirement.id || requirement.tool_call_id}
            tool={requirement.tool_name}
            args={requirement.args ?? {}}
            missing={requirement.missing ?? []}
            connector={isMcpActionRequirement(requirement)}
          />
        ))}
      </ul>
      <MissingDetails missing={missing} />
      {pending.level ? (
        <p className="text-xs text-muted-foreground" data-approval-level>
          Approval level: {pending.level}
        </p>
      ) : null}
      <div className="flex gap-2">
        <Button type="button" size="sm" onClick={() => decide(true)} disabled={incomplete}>
          Approve
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={() => decide(false)}>
          Reject
        </Button>
      </div>
    </div>
  )
}

/** Which routine a report came from and when its run finished, with a link to the run. */
function ReportCaption({ report }: { report: AgentReport | null }) {
  if (!report) return null
  return (
    <p
      className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground"
      data-testid="report-caption"
    >
      <span className="font-medium text-foreground">{report.routine}</span>
      {report.at ? <span>{istTime(report.at)}</span> : null}
      {report.runChat !== null ? (
        <Link
          to={`/agent/c/${report.runChat}`}
          className="underline underline-offset-4"
          aria-label={
            report.at
              ? `See run of ${report.routine}, ${istTime(report.at)}`
              : `See run of ${report.routine}`
          }
        >
          See run
        </Link>
      ) : null}
    </p>
  )
}

// ---------------------------------------------------------------------------
// The message
// ---------------------------------------------------------------------------

export interface MessageProps {
  message: AgentMessage
  /** Resume a paused run. Omitted where the surface cannot approve anything. */
  onConfirm?: (decisions: Record<string, boolean>) => void
  /**
   * Replace this question and discard everything after it. Omitted where the
   * surface cannot edit, and while a turn is streaming.
   */
  onEdit?: (messageId: string, text: string) => void
  /** Ask the last question again. Offered on a turn that failed. */
  onRetry?: () => void
  /**
   * Answer this turn's questions with the trader's next message. Offered only
   * on the newest message, so a card nothing has been said after.
   */
  onAnswer?: (text: string) => void
  /** Undo this fresh start. Offered only while no message follows it and nothing runs. */
  onUndoFreshStart?: (dividerId: string) => void
  /** True while any turn is streaming. Editing mid-run would race the answer. */
  busy?: boolean
  /** Whether the turn's tokens and cost show under it: the `show_usage` agent setting. */
  showUsage?: boolean
  /** The colour of the bot answering, for its mascot while the turn runs; the built-in bot's look by default. */
  mascotColor?: string | null
  /** The face ink and body of the bot answering, for the same mascot. */
  mascotFace?: 'white' | 'black' | null
  mascotShape?: string | null
  /**
   * Whether the turn's tool steps and reasoning show: the `show_tool_calls`
   * agent setting. Off, the turn shows its live status line and its answer;
   * approvals, questions, charts, errors and failed actions show either way.
   */
  showToolCalls?: boolean
  /** Whether the trader's own message wears the bot's colour: `color_user_bubbles`. */
  colorBubble?: boolean
  className?: string
}

/**
 * Render one turn.
 *
 * @param message - The turn, live or rehydrated from a stored conversation.
 */
export const Message = memo(function Message({
  message,
  onConfirm,
  onEdit,
  onRetry,
  onAnswer,
  onUndoFreshStart,
  busy = false,
  showUsage = false,
  mascotColor = BUILTIN_LOOK.color,
  mascotFace = BUILTIN_LOOK.face_color,
  mascotShape = BUILTIN_LOOK.shape,
  showToolCalls = true,
  colorBubble = false,
  className,
}: MessageProps) {
  const [editing, setEditing] = useState(false)
  const time = useExactTime(message.at)
  const split = useMemo(
    () => (message.role === 'assistant' ? splitAtOpenFence(message.content) : null),
    [message.role, message.content]
  )
  const steps = useMemo(
    () => message.tools.flatMap((tool) => (typeof tool.at === 'number' ? [tool.at] : [])),
    [message.tools]
  )
  const parts = useMemo(
    () => splitTurn(split?.closed ?? '', message.viz, message.engineRequests, steps),
    [split?.closed, message.viz, message.engineRequests, steps]
  )
  const waitsOnRequest = message.engineRequests.some(
    (request) => request.outcome.status === 'pending'
  )
  const failed = useMemo(
    () => (showToolCalls ? [] : failedActions(message.tools)),
    [showToolCalls, message.tools]
  )
  const media = useMemo(() => turnMedia(message.tools), [message.tools])

  if (message.role === 'compaction') {
    return (
      <CompactionDivider
        id={message.id}
        summary={message.compaction?.summary ?? message.content}
        by={message.compaction?.by}
        onUndo={onUndoFreshStart}
        className={className}
      />
    )
  }

  if (message.role === 'user' && message.origin) {
    const Icon = OPENING_ICONS[message.origin]
    const { line, detail, source } = openingParts(message.origin, message.content)
    const printed = source === CODE_OUTPUT
    return (
      <div
        className={cn('px-4 text-xs text-muted-foreground', className)}
        data-message-id={message.id}
        {...time.props}
      >
        <div className="flex items-start justify-center gap-1.5">
          <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          <span className="min-w-0 break-words">{line}</span>
        </div>
        {detail ? (
          <details className="mx-auto mt-1 max-w-[85%]" open={printed}>
            <summary className="cursor-pointer text-center">
              {printed ? 'What its code printed' : 'What started it'}
            </summary>
            <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted/60 p-2 font-mono text-[11px]">
              {detail}
            </pre>
          </details>
        ) : null}
        <ExactTimeLine text={time.shown} className="mt-1 text-center" />
      </div>
    )
  }

  if (message.role === 'user') {
    if (editing && onEdit) {
      // Full width while editing. The bubble is right-aligned and capped at
      // 85%, which is right for reading and cramped for writing.
      return (
        <div className={cn('flex justify-end', className)} data-message-id={message.id}>
          <MessageEditor
            value={message.content}
            onCancel={() => setEditing(false)}
            onSend={(text) => {
              setEditing(false)
              onEdit(message.id, text)
            }}
            className="w-full"
          />
        </div>
      )
    }

    return (
      <div
        className={cn('group flex flex-col items-end gap-1', className)}
        data-message-id={message.id}
        {...time.props}
      >
        {/* Above the bubble, because a file is context for the question rather
            than part of it. There is no image to show: the server records what
            a file was and never its bytes. */}
        {message.attachments.length > 0 && (
          <div className="flex max-w-[85%] flex-wrap justify-end gap-1.5">
            {message.attachments.map((item) => (
              <AttachmentChip
                key={`${item.name}-${item.size}`}
                name={item.name}
                kind={item.kind}
                size={item.size}
              />
            ))}
          </div>
        )}
        <div
          className={cn(
            'max-w-[85%] rounded-2xl rounded-br-md px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words',
            !colorBubble && 'bg-primary text-primary-foreground'
          )}
          style={colorBubble ? userBubbleStyle(mascotColor) : undefined}
          data-testid="user-bubble"
        >
          {message.content}
          {message.sentMidTurn && (
            <div
              className={cn(
                'mt-1 text-xs leading-4',
                colorBubble ? 'opacity-90' : 'text-primary-foreground/75'
              )}
            >
              sent mid-turn
            </div>
          )}
        </div>
        <ExactTimeLine text={time.shown} />
        <MessageActions
          text={message.content}
          onEdit={onEdit ? () => setEditing(true) : undefined}
          disabled={busy}
        />
      </div>
    )
  }

  return (
    <div className={cn('group space-y-3', className)} data-message-id={message.id} {...time.props}>
      <ReportCaption report={message.report} />
      {message.compaction?.by === 'engine' && <EngineCompactionNote />}
      {showToolCalls && message.reasoning && <Reasoning text={message.reasoning} />}
      {showToolCalls && message.tools.length > 0 && (
        <ToolTimeline
          tools={message.tools}
          live={message.streaming}
          textLength={message.content.length}
        />
      )}
      {!showToolCalls && (
        <McpAppCards
          tools={message.tools}
          live={message.streaming}
          textLength={message.content.length}
        />
      )}
      {/* Fragments, not wrappers: the turn's `space-y-3` spaces DOM children,
          so a div per part would move every gap one level down. */}
      {parts.map((part) => (
        <Fragment key={part.key}>
          {part.text ? <Prose text={part.text} /> : null}
          {part.viz ? <VizBlock item={part.viz} streaming={message.streaming} /> : null}
          {part.request ? <EngineRequestCard item={part.request} live={message.streaming} /> : null}
        </Fragment>
      ))}
      {split?.hasOpenFence && (
        <CodeArtifact code={split.openCode} language={split.openLanguage} streaming />
      )}
      <MediaItems items={media} />
      {failed.map((item) => (
        <p
          key={item.id}
          className={cn(
            'rounded-md border px-2.5 py-1.5 text-xs leading-relaxed',
            NOTICE_CLASSES.error
          )}
          data-testid="failed-action"
        >
          {item.text}
        </p>
      ))}
      {message.streaming && !waitsOnRequest && (
        <TurnStatusLine
          answerId={message.id}
          color={mascotColor}
          faceColor={mascotFace}
          shape={mascotShape}
        />
      )}
      <Notices notices={message.notices} />
      {message.questions.map((set) => (
        <QuestionCard key={set.id} set={set} onAnswer={onAnswer} />
      ))}
      {message.pending && onConfirm && (
        <PendingConfirm pending={message.pending} onConfirm={onConfirm} />
      )}
      {message.quickModel && (
        <p className="text-xs text-muted-foreground" data-testid="quick-model-note">
          Answered by the quick model, {message.quickModel}
        </p>
      )}
      {message.backup && (
        <p className="text-xs text-muted-foreground" data-testid="backup-model-note">
          {message.backup.reason} {message.backup.model}, your backup model, answered instead. It
          cannot place orders.
        </p>
      )}
      {showUsage && message.usage && <UsageBadge usage={message.usage} />}
      {/* Actions last, so they sit under the answer rather than over it. Not
          offered mid-stream: copying half an answer is rarely what was meant. */}
      {!message.streaming && (
        <MessageActions text={message.content} onRetry={onRetry} disabled={busy} />
      )}
      <ExactTimeLine text={time.shown} />
    </div>
  )
})

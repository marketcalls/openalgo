import { type AgentQuestionSet, readQuestionSet } from './questions'

/** What makes an assistant message a routine's report: which routine, which run, when. */
export interface AgentReport {
  routineId: number | null
  routine: string
  runId: number | null
  /** The chat the run worked in, which "See run" opens. */
  runChat: number | null
  /** UTC ISO of when the run finished. */
  at: string
  /** The question its last line asked with `NEEDS INPUT:`, if any. */
  question: AgentQuestionSet | null
}

function id(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/**
 * A stored `report` entry as the message reads it.
 *
 * @param entry - The entry the server wrote with the report.
 * @returns The report, or null when the entry names no routine.
 */
export function readReport(entry: Record<string, unknown>): AgentReport | null {
  const routine = text(entry.routine)
  if (!routine) return null
  const asked = text(entry.question).trim()
  return {
    routineId: id(entry.routine_id),
    routine,
    runId: id(entry.run_id),
    runChat: id(entry.run_chat),
    at: text(entry.at),
    question: asked
      ? readQuestionSet({
          id: text(entry.item) || `report-${text(entry.run_id)}`,
          questions: [{ question: asked, options: [] }],
        })
      : null,
  }
}

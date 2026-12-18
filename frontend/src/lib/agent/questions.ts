/** One of the answers the model offered for a question. */
export interface AgentQuestionOption {
  label: string
  description?: string
}

/** One question of an `ask_trader` card. */
export interface AgentQuestion {
  question: string
  /** A word or two naming the question, for its tab. */
  header?: string
  multiSelect?: boolean
  options: AgentQuestionOption[]
}

/** The questions one `ask_trader` call put to the trader. */
export interface AgentQuestionSet {
  id: string
  questions: AgentQuestion[]
}

/** Longest answer in the trader's own words to one question. */
export const MAX_OWN_WORDS = 2000

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function readOption(value: unknown): AgentQuestionOption | null {
  if (!value || typeof value !== 'object') return null
  const record = value as Record<string, unknown>
  const label = text(record.label)
  if (!label) return null
  const description = text(record.description)
  return description ? { label, description } : { label }
}

function readQuestion(value: unknown): AgentQuestion | null {
  if (!value || typeof value !== 'object') return null
  const record = value as Record<string, unknown>
  const question = text(record.question)
  if (!question) return null
  const options = (Array.isArray(record.options) ? record.options : [])
    .map(readOption)
    .filter((option): option is AgentQuestionOption => option !== null)
  const header = text(record.header)
  return {
    question,
    ...(header ? { header } : {}),
    ...(record.multiSelect === true ? { multiSelect: true } : {}),
    options,
  }
}

/**
 * A `question` frame, live or stored, as the card reads it.
 *
 * @param raw - The frame or the stored sidecar entry.
 * @returns The set, or null when it carries no question to show.
 */
export function readQuestionSet(raw: unknown): AgentQuestionSet | null {
  if (!raw || typeof raw !== 'object') return null
  const record = raw as Record<string, unknown>
  const questions = (Array.isArray(record.questions) ? record.questions : [])
    .map(readQuestion)
    .filter((question): question is AgentQuestion => question !== null)
  if (questions.length === 0) return null
  return { id: text(record.id) || questions[0].question, questions }
}

/**
 * The message that answers a card: a `Q:` and `A:` pair for each question
 * answered, several picks joined with commas.
 *
 * @param questions - The card's questions.
 * @param answers - For each question, the picked labels and any words of the trader's own.
 * @returns The message, empty when nothing is answered.
 */
export function answerText(
  questions: readonly AgentQuestion[],
  answers: readonly (readonly string[])[]
): string {
  return questions
    .flatMap((question, index) => {
      const picked = (answers[index] ?? []).map((value) => value.trim()).filter(Boolean)
      return picked.length ? [`Q: ${question.question}\nA: ${picked.join(', ')}`] : []
    })
    .join('\n\n')
}

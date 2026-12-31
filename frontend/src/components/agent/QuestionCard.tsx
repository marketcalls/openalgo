import { Check, SendHorizontal } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  type AgentQuestion,
  type AgentQuestionOption,
  type AgentQuestionSet,
  answerText,
  MAX_OWN_WORDS,
} from '@/lib/agent/questions'
import { cn } from '@/lib/utils'

interface Draft {
  picked: string[]
  own: string
}

const EMPTY: Draft = { picked: [], own: '' }

function answersOf(draft: Draft | undefined): string[] {
  const own = draft?.own.trim() ?? ''
  const picked = draft?.picked ?? []
  return own ? [...picked, own] : picked
}

function tabLabel(question: AgentQuestion, index: number): string {
  return question.header ?? `Question ${index + 1}`
}

export interface QuestionCardProps {
  set: AgentQuestionSet
  /**
   * Sends the answer as the trader's next message. Omitted once the card can
   * no longer be answered, because something was said after it.
   */
  onAnswer?: (text: string) => void
}

/**
 * The questions the model asked with `ask_trader`: the likely answers as
 * buttons and room for the trader's own words. A single question with one
 * pick sends on the tap; otherwise each question is a tab and Send sends them
 * all.
 */
export function QuestionCard({ set, onAnswer }: QuestionCardProps) {
  const { questions } = set
  const [drafts, setDrafts] = useState<Record<number, Draft>>({})
  const [active, setActive] = useState(0)
  const [sent, setSent] = useState(false)

  if (!onAnswer || sent) return <AskedQuestions questions={questions} sent={sent} />

  const index = Math.min(active, questions.length - 1)
  const current = questions[index]
  const draft = drafts[index] ?? EMPTY
  const multi = current.multiSelect === true
  const chosen = new Set(draft.picked)
  const oneTap = questions.length === 1 && !multi && current.options.length > 0
  const answered = questions.map((_, at) => answersOf(drafts[at]).length > 0)

  const send = (final: Record<number, Draft>) => {
    const text = answerText(
      questions,
      questions.map((_, at) => answersOf(final[at]))
    )
    if (!text || questions.some((_, at) => answersOf(final[at]).length === 0)) return
    setSent(true)
    onAnswer(text)
  }

  const nextOpen = (final: Record<number, Draft>) => {
    const open = questions.findIndex((_, at) => at !== index && answersOf(final[at]).length === 0)
    if (open >= 0) setActive(open)
  }

  const choose = (label: string) => {
    const picked = multi
      ? draft.picked.includes(label)
        ? draft.picked.filter((entry) => entry !== label)
        : [...draft.picked, label]
      : [label]
    const next = { ...drafts, [index]: { picked, own: multi ? draft.own : '' } }
    setDrafts(next)
    if (oneTap) send(next)
    else if (!multi) nextOpen(next)
  }

  const submitOwn = (event: FormEvent) => {
    event.preventDefault()
    if (!draft.own.trim()) return
    if (questions.every((_, at) => answersOf(drafts[at]).length > 0)) send(drafts)
    else nextOpen(drafts)
  }

  return (
    <section
      aria-label="Questions for you"
      className="space-y-3 rounded-lg border border-border bg-card p-3"
    >
      {questions.length > 1 && (
        <div role="tablist" aria-label="Questions" className="flex flex-wrap gap-1.5">
          {questions.map((question, at) => (
            <Button
              key={`${at}-${question.question}`}
              type="button"
              role="tab"
              size="sm"
              variant="ghost"
              aria-selected={at === index}
              className={cn(
                'h-7 gap-1 border px-2.5 text-xs',
                at === index
                  ? 'border-border bg-muted font-semibold text-foreground'
                  : 'border-transparent text-muted-foreground'
              )}
              onClick={() => setActive(at)}
            >
              {answered[at] && <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden />}
              {tabLabel(question, at)}
            </Button>
          ))}
        </div>
      )}
      <p className="text-sm font-medium whitespace-pre-wrap text-foreground">{current.question}</p>
      {multi && <p className="text-xs text-muted-foreground">Pick all that apply.</p>}
      {current.options.length > 0 && (
        <fieldset aria-label={current.question} className="flex min-w-0 flex-col gap-1.5">
          {current.options.map((option) => (
            <OptionButton
              key={option.label}
              option={option}
              picked={chosen.has(option.label)}
              onPick={() => choose(option.label)}
            />
          ))}
        </fieldset>
      )}
      <form onSubmit={submitOwn} className="flex items-center gap-1.5">
        <Input
          value={draft.own}
          maxLength={MAX_OWN_WORDS}
          onChange={(event) =>
            setDrafts({
              ...drafts,
              [index]: { picked: multi ? draft.picked : [], own: event.target.value },
            })
          }
          placeholder={current.options.length > 0 ? 'Something else' : 'Your answer'}
          aria-label={current.options.length > 0 ? 'Something else' : 'Your answer'}
          className="h-8 text-sm"
        />
        <Button
          type="submit"
          size="icon-sm"
          variant="ghost"
          disabled={!draft.own.trim()}
          aria-label="Answer in your own words"
        >
          <SendHorizontal className="h-4 w-4" aria-hidden />
        </Button>
      </form>
      {!oneTap && (
        <div className="flex justify-end">
          <Button
            type="button"
            size="sm"
            disabled={!answered.every(Boolean)}
            onClick={() => send(drafts)}
          >
            {questions.length > 1 ? 'Send answers' : 'Send'}
          </Button>
        </div>
      )}
    </section>
  )
}

function OptionButton({
  option,
  picked,
  onPick,
}: {
  option: AgentQuestionOption
  picked: boolean
  onPick: () => void
}) {
  return (
    <Button
      type="button"
      variant="outline"
      aria-pressed={picked}
      onClick={onPick}
      className={cn(
        'h-auto justify-between gap-3 px-3 py-2 text-left whitespace-normal',
        picked && 'border-primary bg-muted ring-1 ring-primary'
      )}
    >
      <span className="flex min-w-0 flex-col items-start gap-0.5">
        <span className="text-sm font-medium">{option.label}</span>
        {option.description && (
          <span className="text-xs font-normal text-muted-foreground">{option.description}</span>
        )}
      </span>
      {picked && <Check className="h-4 w-4 shrink-0 text-primary" aria-hidden />}
    </Button>
  )
}

function AskedQuestions({ questions, sent }: { questions: AgentQuestion[]; sent: boolean }) {
  return (
    <section
      aria-label="Questions asked"
      className="space-y-2 rounded-lg border border-border bg-muted/30 p-3"
    >
      {questions.map((question, at) => (
        <div key={`${at}-${question.question}`} className="space-y-1">
          <p className="text-sm whitespace-pre-wrap text-foreground">{question.question}</p>
          {question.options.length > 0 && (
            <p className="text-xs text-muted-foreground">
              {question.options.map((option) => option.label).join(', ')}
            </p>
          )}
        </div>
      ))}
      {sent && <p className="text-xs text-muted-foreground">Answer sent.</p>}
    </section>
  )
}

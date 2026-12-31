import type { ReasoningEffort } from '@/api/agent'

export interface ReasoningChoice {
  value: ReasoningEffort
  label: string
  hint: string
}

/** The reasoning efforts, in the order offered, with the words every picker uses for them. */
export const REASONING_CHOICES: ReasoningChoice[] = [
  { value: 'off', label: 'Auto', hint: "The model's own setting" },
  { value: 'low', label: 'Low', hint: 'Fastest answers' },
  { value: 'medium', label: 'Medium', hint: 'Thinks a little first' },
  { value: 'high', label: 'High', hint: 'Thinks longest, for hard questions' },
]

export function reasoningLabel(effort: ReasoningEffort): string {
  return REASONING_CHOICES.find((choice) => choice.value === effort)?.label ?? 'Auto'
}

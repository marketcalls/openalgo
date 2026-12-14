import { Alert, AlertDescription } from '@/components/ui/alert'

export type OutcomeTone = 'ok' | 'warning' | 'error'

/** The sentence an engine action ended with, and how it reads. */
export interface Outcome {
  tone: OutcomeTone
  text: string
}

export function OutcomeLine({ outcome }: { outcome: Outcome | null }) {
  if (!outcome) return null
  if (outcome.tone === 'ok') {
    return <output className="block text-xs text-muted-foreground">{outcome.text}</output>
  }
  return (
    <Alert variant={outcome.tone === 'warning' ? 'warning' : 'destructive'}>
      <AlertDescription>{outcome.text}</AlertDescription>
    </Alert>
  )
}

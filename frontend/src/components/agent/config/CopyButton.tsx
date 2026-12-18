import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { copyText } from '@/lib/clipboard'

const FEEDBACK_MS = 1500

type CopyOutcome = 'idle' | 'copied' | 'failed'

export interface CopyButtonProps {
  text: string
  label: string
  disabled?: boolean
}

export function CopyButton({ text, label, disabled = false }: CopyButtonProps) {
  const [outcome, setOutcome] = useState<CopyOutcome>('idle')

  useEffect(() => {
    if (outcome === 'idle') return
    const timer = window.setTimeout(() => setOutcome('idle'), FEEDBACK_MS)
    return () => window.clearTimeout(timer)
  }, [outcome])

  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={disabled || !text}
      onClick={() => {
        void copyText(text).then((ok) => setOutcome(ok ? 'copied' : 'failed'))
      }}
    >
      {outcome === 'copied'
        ? 'Copied'
        : outcome === 'failed'
          ? 'Select and copy it by hand'
          : label}
    </Button>
  )
}

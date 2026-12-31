import { Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { SETUP_JOBS } from '@/lib/agent/setup'

export interface SetupCardProps {
  botName: string
  /** True while a turn runs, so a second pick cannot start another. */
  disabled: boolean
  /** Sends the job as the chat's first message, asking the bot to set itself up. */
  onPick: (job: string) => void
  /** The trader describes the job in the composer instead. */
  onOther: () => void
}

/**
 * A new bot's first chat: the jobs it can set itself up for, and Something
 * else. A pick starts a chat in which the bot asks what it needs and then
 * writes its own description and standing instructions.
 */
export function SetupCard({ botName, disabled, onPick, onOther }: SetupCardProps) {
  return (
    <section
      aria-labelledby="setup-card-title"
      className="w-full max-w-md space-y-3 rounded-md border border-line bg-raised p-3 text-left [--tw-border-style:var(--rule-style)]"
    >
      <div className="space-y-1">
        <p className="flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-text-3 uppercase">
          <Sparkles className="h-3.5 w-3.5" aria-hidden />
          Pick a starting point
        </p>
        <h2 id="setup-card-title" className="text-sm font-medium text-foreground">
          What should I help you with first?
        </h2>
        <p className="text-xs leading-relaxed text-text-2">
          {botName} sets itself up for the job you pick, asking what it needs first. Something else
          lets you describe the job yourself.
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        {SETUP_JOBS.map((job) => (
          <Button
            key={job}
            type="button"
            variant="outline"
            disabled={disabled}
            onClick={() => onPick(job)}
            className="h-auto justify-start bg-surface px-3 py-2 text-left text-sm font-normal whitespace-normal pointer-coarse:min-h-11"
          >
            {job}
          </Button>
        ))}
        <Button
          type="button"
          variant="ghost"
          disabled={disabled}
          onClick={onOther}
          className="h-auto justify-start px-3 py-2 text-left text-sm font-normal whitespace-normal pointer-coarse:min-h-11"
        >
          Something else
        </Button>
      </div>
    </section>
  )
}

import { Pause, Play } from 'lucide-react'
import { useId } from 'react'
import type { RoutineBotRef, RoutineScope } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import type { UseAutomationSwitchesResult } from '@/lib/agent/automationSwitches'
import { cn } from '@/lib/utils'

export const AUTOMATIONS_ON = 'Automations on'

interface BotSwitchProps {
  bot: RoutineBotRef
  name: string
  switches: UseAutomationSwitchesResult
  className?: string
}

/** A bot's "Automations on": off holds all its automations, each keeping its own switch. */
export function BotAutomationsSwitch({ bot, name, switches, className }: BotSwitchProps) {
  const id = useId()
  return (
    <div className={cn('flex shrink-0 items-center gap-2', className)}>
      <Switch
        id={id}
        aria-label={`${name}: ${AUTOMATIONS_ON}`}
        checked={switches.botOn(bot)}
        disabled={switches.switchingBot(bot)}
        onCheckedChange={(on) => switches.setBotOn(bot, on)}
      />
      <Label htmlFor={id} className="text-xs font-normal text-muted-foreground">
        {AUTOMATIONS_ON}
      </Label>
    </div>
  )
}

/** Pause every bot's automations at once, or resume them; no bot's or automation's switch changes. */
export function PauseAllButton({
  switches,
  className,
}: {
  switches: UseAutomationSwitchesResult
  className?: string
}) {
  const paused = switches.switches?.paused_all === true
  return (
    <Button
      type="button"
      size="sm"
      variant={paused ? 'default' : 'outline'}
      className={className}
      disabled={switches.switches === null || switches.pausing}
      onClick={() => switches.setPausedAll(!paused)}
    >
      {paused ? <Play aria-hidden /> : <Pause aria-hidden />}
      {paused ? 'Resume all' : 'Pause all'}
    </Button>
  )
}

/** Why no automation of this view runs now, and what turns them back on. */
export function PausedNotice({
  bot,
  name,
  switches,
}: {
  bot: RoutineScope
  name: string
  switches: UseAutomationSwitchesResult
}) {
  const message = pausedMessage(bot, name, switches)
  if (!message && !switches.error) return null
  return (
    <Alert variant={switches.error ? 'destructive' : 'default'}>
      <AlertDescription role={switches.error ? 'alert' : 'status'}>
        {switches.error ? `${switches.error}. Try again.` : message}
      </AlertDescription>
    </Alert>
  )
}

function pausedMessage(
  bot: RoutineScope,
  name: string,
  switches: UseAutomationSwitchesResult
): string | null {
  if (switches.switches?.paused_all) {
    return bot === 'all'
      ? "Pause all is on, so no routine, check-back or price watch of any bot runs. A routine's times passed while paused are skipped, and a check-back waits. Press Resume all to run them again."
      : 'Pause all is on, so no automation runs. Open All bots and press Resume all to run them again.'
  }
  if (bot !== 'all' && !switches.botOn(bot)) {
    return `${name}'s automations are off, so none of its routines, check-backs or price watches runs, and each keeps its own switch. Turn on ${AUTOMATIONS_ON} to run them again.`
  }
  return null
}

import { Square } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { mascotFill, readableOn } from '@/lib/agent/mascot/palette'

interface StopTurnButtonProps {
  /** The working bot's colour, as its mascot wears it; null wears the mascot's fallback. */
  color: string | null
  onStop: () => void
}

/** Stop, in the colour of the bot whose turn it ends. */
export function StopTurnButton({ color, onStop }: StopTurnButtonProps) {
  return (
    <Button
      type="button"
      size="icon-sm"
      onClick={onStop}
      aria-label="Stop the running turn"
      title="Stop"
      className="border-transparent hover:opacity-90"
      style={{ backgroundColor: mascotFill(color), color: readableOn(color) }}
      data-testid="stop-turn"
    >
      <Square className="h-3.5 w-3.5 fill-current" aria-hidden />
    </Button>
  )
}

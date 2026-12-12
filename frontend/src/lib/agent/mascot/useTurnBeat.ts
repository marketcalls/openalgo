import { useState } from 'react'
import type { MascotBeat, MascotBeatCue } from './motion'

interface Seen {
  running: boolean
  botKey: string
  failed: boolean
}

function beatFor(before: Seen, now: Seen): MascotBeat | null {
  if (before.botKey !== now.botKey) return 'switch'
  if (!before.failed && now.failed) return 'alert'
  if (before.running && !now.running && !now.failed) return 'celebrate'
  return null
}

/**
 * The beat a chat's mascot plays: a turn of the head when the chat changes bot,
 * an alert when a turn fails and a celebration when one ends well.
 */
export function useTurnBeat(
  running: boolean,
  botKey: string,
  failed: boolean
): MascotBeatCue | null {
  const [seen, setSeen] = useState<Seen>({ running, botKey, failed })
  const [cue, setCue] = useState<MascotBeatCue | null>(null)
  if (seen.running !== running || seen.botKey !== botKey || seen.failed !== failed) {
    const now = { running, botKey, failed }
    setSeen(now)
    const kind = beatFor(seen, now)
    if (kind) setCue({ kind, nonce: (cue?.nonce ?? 0) + 1 })
  }
  return cue
}

import { useEffect, useState } from 'react'
import { secondsLeft } from './deviceSignIn'

const TICK_MS = 1000

/** Whole seconds until `expiresAt` (unix seconds), re-read every second until it reaches zero. */
export function useSecondsLeft(expiresAt: number | null): number | null {
  const [now, setNow] = useState(() => Date.now())
  const remaining = secondsLeft(expiresAt, now)
  const ticking = remaining !== null && remaining > 0

  useEffect(() => {
    if (!ticking) return
    const timer = window.setInterval(() => setNow(Date.now()), TICK_MS)
    return () => window.clearInterval(timer)
  }, [ticking])

  return remaining
}

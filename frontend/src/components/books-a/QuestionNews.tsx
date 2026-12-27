import { useEffect, useRef, useState } from 'react'

const EVERY_MS = 5000

interface Told {
  /** The quantity of each position the question names, by the name to say. */
  quantities: ReadonlyMap<string, number>
  /** Why those may not be what is open now, or null when they are fresh. */
  unsure: string | null
}

function newsSince(told: Told, now: Told): string {
  const names = new Set([...told.quantities.keys(), ...now.quantities.keys()])
  const changed = [...names].filter(
    (name) => told.quantities.get(name) !== now.quantities.get(name)
  )
  const changes = changed.map((name) => {
    const quantity = now.quantities.get(name)
    return quantity === undefined ? `${name} is closed.` : `${name} is now ${quantity}.`
  })
  return [
    ...(now.unsure === told.unsure ? [] : [now.unsure ?? 'The positions are refreshed.']),
    ...(changed.length > 3 ? [`${changed.length} quantities changed.`] : changes),
  ].join(' ')
}

/**
 * Tells a screen reader what has changed in a question since it was read out. At once, then every
 * few seconds at most with the latest, so that a busy market does not talk without end.
 */
export function QuestionNews({ quantities, unsure }: Told) {
  const [news, setNews] = useState('')
  const told = useRef({ quantities, unsure, at: 0 })

  useEffect(() => {
    const next = newsSince(told.current, { quantities, unsure })
    if (!next) return
    const timer = setTimeout(
      () => {
        told.current = { quantities, unsure, at: Date.now() }
        setNews(next)
      },
      Math.max(0, told.current.at + EVERY_MS - Date.now())
    )
    return () => clearTimeout(timer)
  }, [quantities, unsure])

  return (
    <p role="status" className="sr-only">
      {news}
    </p>
  )
}

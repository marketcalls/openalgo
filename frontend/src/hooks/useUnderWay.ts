import { useCallback, useState } from 'react'

/** Keeps the names of requests that have no answer yet, so that their buttons can be off. */
export function useUnderWay() {
  const [underWay, setUnderWay] = useState<readonly string[]>([])
  const track = useCallback(async (name: string, request: () => Promise<void>) => {
    setUnderWay((names) => [...names, name])
    try {
      await request()
    } finally {
      setUnderWay((names) => names.filter((_, at) => at !== names.indexOf(name)))
    }
  }, [])
  return { underWay, track }
}

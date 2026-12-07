import { act } from '@testing-library/react'

type Handler = (payload?: unknown) => void

/**
 * The app's Socket.IO connection, for a test that mocks `SocketProvider`:
 * `push` delivers a server event, `reconnect` fires the manager's reconnect.
 */
export function fakeSocket() {
  const handlers = new Map<string, Set<Handler>>()
  const manager = new Map<string, Set<Handler>>()
  const add = (map: Map<string, Set<Handler>>, name: string, handler: Handler) => {
    if (!map.has(name)) map.set(name, new Set())
    map.get(name)?.add(handler)
  }
  return {
    on: (name: string, handler: Handler) => add(handlers, name, handler),
    off: (name: string, handler: Handler) => handlers.get(name)?.delete(handler),
    io: {
      on: (name: string, handler: Handler) => add(manager, name, handler),
      off: (name: string, handler: Handler) => manager.get(name)?.delete(handler),
    },
    push: (name: string, payload?: unknown) =>
      act(() => {
        for (const handler of handlers.get(name) ?? []) handler(payload)
      }),
    reconnect: () =>
      act(() => {
        for (const handler of manager.get('reconnect') ?? []) handler()
      }),
    listeners: () => [...handlers.values()].reduce((sum, set) => sum + set.size, 0),
    reset: () => {
      handlers.clear()
      manager.clear()
    },
  }
}

/** One socket for the whole test file; `SocketProvider` mocks hand it out. */
export const testSocket = fakeSocket()

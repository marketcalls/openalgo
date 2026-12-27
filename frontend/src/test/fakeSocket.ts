import { act } from '@testing-library/react'

type Handler = (payload?: unknown) => void

/**
 * The app's Socket.IO connection, for a test that mocks `SocketProvider`:
 * `push` delivers a server event, `connect` fires the socket's connect.
 */
export function fakeSocket() {
  const handlers = new Map<string, Set<Handler>>()
  const emit = (name: string, payload?: unknown) =>
    act(() => {
      for (const handler of handlers.get(name) ?? []) handler(payload)
    })
  return {
    on: (name: string, handler: Handler) => {
      if (!handlers.has(name)) handlers.set(name, new Set())
      handlers.get(name)?.add(handler)
    },
    off: (name: string, handler: Handler) => handlers.get(name)?.delete(handler),
    push: emit,
    connect: () => emit('connect'),
    listeners: () => [...handlers.values()].reduce((sum, set) => sum + set.size, 0),
    reset: () => handlers.clear(),
  }
}

/** One socket for the whole test file; `SocketProvider` mocks hand it out. */
export const testSocket = fakeSocket()

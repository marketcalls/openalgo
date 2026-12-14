/**
 * What the composer's context ring does, on the Agent chat and the /trading
 * panel alike: read how full the model is, compact the chat, start it fresh
 * (Ctrl+Shift+K in this chat's message box) or undo that, and answer the bare
 * `/compact` and `/context` commands.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  type ChatMessage,
  agentErrorMessage,
  compactConversation,
  startFresh,
  undoFreshStart,
} from '@/api/agent'
import { type CommandHandler, NOTHING_TO_COMPACT, STOP_BEFORE_COMPACT } from './composerCommands'
import { type ContextReading, contextReading } from './context'
import { hydrateCompaction } from './hydrate'
import { storedRow } from './nextTurn'
import type { AgentMessage } from './useAgentStream'

export const START_FRESH_KEYS = 'Ctrl+Shift+K'
export const STOP_BEFORE_FRESH = 'Stop the answer first, then start fresh.'
export const NOTHING_TO_START_FRESH =
  'There is nothing to start fresh from: this chat is still empty.'

/** Ctrl+Shift+K, or Cmd+Shift+K on a Mac, pressed in this chat's message box. */
export function isStartFreshKey(
  event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>
): boolean {
  return (
    (event.ctrlKey || event.metaKey) &&
    event.shiftKey &&
    !event.altKey &&
    event.key.toLowerCase() === 'k'
  )
}

/** The fresh start the thread offers to undo: the newest message, while nothing runs. */
export function undoableFreshStart(
  messages: readonly AgentMessage[],
  running: boolean
): string | null {
  const last = messages.at(-1)
  return !running && last?.role === 'compaction' && last.compaction?.by === 'fresh' ? last.id : null
}

export interface ContextControls {
  reading: ContextReading | null
  /** The ring's popover is open. */
  open: boolean
  setOpen: (open: boolean) => void
  compacting: boolean
  startingFresh: boolean
  /** Why the last compact or fresh start did not happen, for the popover. */
  note: string | null
  compact: () => void
  startFresh: () => void
  /** Puts back what the fresh start `dividerId` replaced, while no message follows it. */
  undoFreshStart: (dividerId: string) => void
  /** The message box's key handler for Ctrl+Shift+K; true when it took the key. */
  shortcut: (
    event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>
  ) => boolean
  handleCommand: CommandHandler
}

export function useContextControls({
  conversationId,
  messages,
  running,
  modelId,
  modelWindow = null,
  onDivider,
  onUndone,
}: {
  conversationId: number | null
  messages: readonly AgentMessage[]
  running: boolean
  /** The model the chat runs on now, which writes an API model's summary. */
  modelId: number | null
  /** That model's window from the catalogue, when it knows it. */
  modelWindow?: number | null
  /** Puts the stored divider into the thread. */
  onDivider: (divider: AgentMessage) => void
  /** Takes an undone fresh start's divider out of the thread. */
  onUndone: (dividerId: string) => void
}): ContextControls {
  const reading = useMemo(() => contextReading(messages, modelWindow), [messages, modelWindow])
  const [open, setOpen] = useState(false)
  const [compacting, setCompacting] = useState(false)
  const [startingFresh, setStartingFresh] = useState(false)
  const [said, setSaid] = useState<{ chat: number | null; text: string | null }>({
    chat: conversationId,
    text: null,
  })
  const note = said.chat === conversationId ? said.text : null
  const working = compacting || startingFresh

  const chat = useRef(conversationId)
  useEffect(() => {
    chat.current = conversationId
  }, [conversationId])
  const setNote = useCallback(
    (text: string | null) => setSaid({ chat: conversationId, text }),
    [conversationId]
  )

  const settle = useCallback(
    (asked: number, call: Promise<ChatMessage>, failed: string) =>
      call
        .then((row) => {
          if (chat.current !== asked) return
          onDivider(hydrateCompaction(row))
          setOpen(false)
        })
        .catch((cause) => {
          if (chat.current !== asked) return
          setSaid({ chat: asked, text: agentErrorMessage(cause, failed) })
          setOpen(true)
        }),
    [onDivider]
  )

  const refusal = useCallback(
    (stop: string, empty: string): string | null => {
      if (running) return stop
      if (conversationId === null) return empty
      return null
    },
    [conversationId, running]
  )

  const compact = useCallback(() => {
    if (working) return
    const refused = refusal(STOP_BEFORE_COMPACT, NOTHING_TO_COMPACT)
    setNote(refused)
    if (refused !== null || conversationId === null) return
    setCompacting(true)
    void settle(
      conversationId,
      compactConversation(conversationId, modelId),
      'Could not summarize this chat'
    ).finally(() => setCompacting(false))
  }, [conversationId, modelId, refusal, setNote, settle, working])

  const begin = useCallback(() => {
    if (working) return
    const refused = refusal(STOP_BEFORE_FRESH, NOTHING_TO_START_FRESH)
    setNote(refused)
    if (refused !== null || conversationId === null) {
      setOpen(true)
      return
    }
    setStartingFresh(true)
    void settle(conversationId, startFresh(conversationId), 'Could not start fresh').finally(() =>
      setStartingFresh(false)
    )
  }, [conversationId, refusal, setNote, settle, working])

  const shortcut = useCallback<ContextControls['shortcut']>(
    (event) => {
      if (!isStartFreshKey(event)) return false
      begin()
      return true
    },
    [begin]
  )

  const undo = useCallback(
    (dividerId: string) => {
      const row = storedRow(dividerId)
      if (working || conversationId === null || row === 0) return
      const asked = conversationId
      setStartingFresh(true)
      undoFreshStart(asked, row)
        .then(() => {
          if (chat.current === asked) onUndone(dividerId)
        })
        .catch((cause) => {
          if (chat.current !== asked) return
          setSaid({ chat: asked, text: agentErrorMessage(cause, 'Could not undo the fresh start') })
          setOpen(true)
        })
        .finally(() => setStartingFresh(false))
    },
    [conversationId, onUndone, working]
  )

  const handleCommand = useCallback<CommandHandler>(
    (command) => {
      if (command === 'context') {
        setNote(null)
        setOpen(true)
        return null
      }
      const refused = refusal(STOP_BEFORE_COMPACT, NOTHING_TO_COMPACT)
      if (refused !== null) return refused
      compact()
      return null
    },
    [compact, refusal, setNote]
  )

  return {
    reading,
    open,
    setOpen,
    compacting,
    startingFresh,
    note,
    compact,
    startFresh: begin,
    undoFreshStart: undo,
    shortcut,
    handleCommand,
  }
}

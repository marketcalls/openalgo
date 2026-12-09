/**
 * The two words the composer answers itself instead of sending: `/compact`
 * condenses the chat now and `/context` shows how full the model's context is.
 *
 * Only the bare word is a command. Anything after it, such as
 * `/compact keep the order ids`, is a question for the model and is sent as
 * typed; the engines never see a command, because their own slash commands
 * are off.
 */

import { useCallback, useState } from 'react'
import type { ContextReading } from './context'

export type ComposerCommand = 'compact' | 'context'

export const STOP_BEFORE_COMPACT = 'Stop the answer first, then compact the chat.'
export const NOTHING_TO_COMPACT = 'There is nothing to compact yet: this chat is still empty.'
export const NO_READING_YET =
  'No context reading yet: the next answer measures how full the model is.'

const COMMAND = /^\/(compact|context)\s*$/i

export function composerCommand(text: string): ComposerCommand | null {
  const match = COMMAND.exec(text.trim())
  return match ? (match[1].toLowerCase() as ComposerCommand) : null
}

/**
 * What the composer does with a command: null once it ran, else the sentence
 * that says why it cannot, which the composer shows over the text it keeps.
 */
export type CommandHandler = (command: ComposerCommand) => string | null

export function useComposerCommands({
  conversationId,
  running,
  reading,
  onCompact,
}: {
  conversationId: number | null
  running: boolean
  reading: ContextReading | null
  onCompact: () => void
}): { contextAsked: boolean; handleCommand: CommandHandler } {
  const [askedIn, setAskedIn] = useState<number | null>(null)

  const handleCommand = useCallback<CommandHandler>(
    (command) => {
      if (command === 'context') {
        if (reading === null || conversationId === null) return NO_READING_YET
        setAskedIn(conversationId)
        return null
      }
      if (running) return STOP_BEFORE_COMPACT
      if (conversationId === null) return NOTHING_TO_COMPACT
      onCompact()
      return null
    },
    [conversationId, onCompact, reading, running]
  )

  return { contextAsked: askedIn !== null && askedIn === conversationId, handleCommand }
}

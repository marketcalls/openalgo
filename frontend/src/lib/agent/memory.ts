import axios from 'axios'
import type { BotMemory, BotMemoryChange, MemoryOwner } from '@/api/agent'

/** The bot whose memory a panel shows. `id` null is the built-in bot. */
export interface MemoryBot {
  id: number | null
  name: string
  color: string | null
  face_color?: 'white' | 'black' | null
  shape?: string | null
}

export function memoryOwner(bot: MemoryBot): MemoryOwner {
  return bot.id ?? 'builtin'
}

/** A write refused because the memory changed since it was read. */
export function isMemoryConflict(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 409
}

export function memoryUsage(memory: BotMemory): string {
  const bytes = `${memory.bytes.toLocaleString()} of ${memory.max_bytes.toLocaleString()} bytes`
  return `${memory.lines} of ${memory.max_lines} lines, ${bytes}`
}

/** Near the cap, at four fifths of either limit. */
export function memoryNearlyFull(memory: BotMemory): boolean {
  return memory.lines >= memory.max_lines * 0.8 || memory.bytes >= memory.max_bytes * 0.8
}

const ACTORS: Record<BotMemoryChange['actor'], string> = {
  bot: 'By the bot',
  person: 'By you',
  undo: 'Undo',
}

export function changeActor(change: Pick<BotMemoryChange, 'actor'>): string {
  return ACTORS[change.actor] ?? change.actor
}

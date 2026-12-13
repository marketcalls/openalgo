import { describe, expect, it } from 'vitest'
import { exactTime, STAMP_GAP_MS, stampedIds, stampLabel, writtenAt } from './timeStamps'

const at = (iso: string) => Date.parse(iso)
const NOW = at('2026-12-13T09:49:00Z')

describe('time stamps', () => {
  it('says the time in IST, as today, yesterday or the date', () => {
    expect(stampLabel(at('2026-12-13T09:49:00Z'), NOW)).toBe('Today 3:19 PM')
    expect(stampLabel(at('2026-12-12T03:35:00Z'), NOW)).toBe('Yesterday 9:05 AM')
    expect(stampLabel(at('2026-12-08T09:49:00Z'), NOW)).toBe('Tue 8 Dec 3:19 PM')
    expect(stampLabel(at('2025-12-08T09:49:00Z'), NOW)).toBe('8 Dec 2025 3:19 PM')
  })

  it('counts the day in IST, so a quarter to midnight UTC is already tomorrow', () => {
    expect(stampLabel(at('2026-12-12T19:00:00Z'), NOW)).toBe('Today 12:30 AM')
  })

  it('gives the exact time to the second', () => {
    expect(exactTime(at('2026-12-13T09:49:42Z'))).toBe('13 Dec 2026, 3:19:42 PM IST')
  })

  it('reads the server time with its offset and nothing else', () => {
    expect(writtenAt('2026-12-13T09:49:42+00:00')).toBe(at('2026-12-13T09:49:42Z'))
    expect(writtenAt('')).toBeNull()
    expect(writtenAt(undefined)).toBeNull()
    expect(writtenAt('yesterday')).toBeNull()
  })

  it('puts a line above the first message, after a quiet spell and on a new IST day', () => {
    const messages = [
      { id: 'a', at: at('2026-12-12T10:00:00Z') },
      { id: 'b', at: at('2026-12-12T10:01:00Z') },
      { id: 'c', at: null },
      { id: 'd', at: at('2026-12-12T10:01:00Z') + STAMP_GAP_MS - 1 },
      { id: 'e', at: at('2026-12-12T10:40:00Z') },
      { id: 'f', at: at('2026-12-12T18:25:00Z') },
      { id: 'g', at: at('2026-12-12T18:35:00Z') },
    ]

    expect([...stampedIds(messages)]).toEqual(['a', 'e', 'f', 'g'])
  })
})

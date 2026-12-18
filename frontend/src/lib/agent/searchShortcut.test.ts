import { describe, expect, it } from 'vitest'
import { isSearchShortcut } from './searchShortcut'

const keys = (key: string, held: Partial<Record<'ctrl' | 'meta' | 'shift' | 'alt', boolean>>) => ({
  key,
  ctrlKey: held.ctrl ?? false,
  metaKey: held.meta ?? false,
  shiftKey: held.shift ?? false,
  altKey: held.alt ?? false,
})

describe('isSearchShortcut', () => {
  it('takes Ctrl+K and Cmd+K, with Caps Lock on too', () => {
    expect(isSearchShortcut(keys('k', { ctrl: true }))).toBe(true)
    expect(isSearchShortcut(keys('k', { meta: true }))).toBe(true)
    expect(isSearchShortcut(keys('K', { ctrl: true }))).toBe(true)
  })

  it('leaves Ctrl+Shift+K, Ctrl+Alt+K and a bare K alone', () => {
    expect(isSearchShortcut(keys('K', { ctrl: true, shift: true }))).toBe(false)
    expect(isSearchShortcut(keys('k', { ctrl: true, alt: true }))).toBe(false)
    expect(isSearchShortcut(keys('k', {}))).toBe(false)
    expect(isSearchShortcut(keys('j', { ctrl: true }))).toBe(false)
  })
})

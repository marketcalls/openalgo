import { beforeEach, describe, expect, it } from 'vitest'
import { migrateAccent, migrateThemeState, useThemeStore } from './themeStore'

describe('the saved accent', () => {
  it.each([
    ['violet', 'violet'],
    ['zinc', 'ink'],
    ['slate', 'ink'],
    ['gray', 'ink'],
    ['neutral', 'ink'],
    ['stone', 'ink'],
    ['green', 'magenta'],
    ['blue', 'magenta'],
    ['orange', 'magenta'],
    ['red', 'magenta'],
    ['rose', 'magenta'],
    ['yellow', 'magenta'],
    ['magenta', 'magenta'],
    ['ink', 'ink'],
  ])('maps %s to %s', (saved, accent) => {
    expect(migrateAccent(saved)).toBe(accent)
  })

  it('maps a missing or unreadable accent to the default', () => {
    expect(migrateAccent(undefined)).toBe('magenta')
    expect(migrateAccent(42)).toBe('magenta')
  })

  it('reads a stored theme with no navigation style as the side rail', () => {
    expect(migrateThemeState({ mode: 'dark', color: 'zinc', appMode: 'live' }, 0)).toEqual({
      mode: 'dark',
      color: 'ink',
      appMode: 'live',
      nav: 'rail',
    })
  })

  it('keeps a saved navigation style', () => {
    expect(
      migrateThemeState({ mode: 'light', color: 'violet', appMode: 'analyzer', nav: 'top' }, 0)
    ).toEqual({ mode: 'light', color: 'violet', appMode: 'analyzer', nav: 'top' })
  })
})

describe('the theme store', () => {
  beforeEach(() => {
    useThemeStore.setState({
      mode: 'light',
      color: 'magenta',
      appMode: 'live',
      nav: 'rail',
      railExpanded: null,
    })
  })

  it('keeps its storage key and saves the navigation style with the theme', () => {
    const options = useThemeStore.persist.getOptions()
    expect(options.name).toBe('openalgo-theme')
    expect(options.version).toBe(1)
    expect(options.partialize?.(useThemeStore.getState())).toEqual({
      mode: 'light',
      color: 'magenta',
      appMode: 'live',
      nav: 'rail',
      railExpanded: null,
    })
  })

  it('follows the screen width until the trader folds or opens the rail', () => {
    expect(useThemeStore.getInitialState().railExpanded).toBeNull()
  })

  it('saves the fold the trader chose, in Analyze mode too', () => {
    useThemeStore.setState({ appMode: 'analyzer' })
    useThemeStore.getState().setRailExpanded(false)
    expect(useThemeStore.persist.getOptions().partialize?.(useThemeStore.getState())).toMatchObject(
      { railExpanded: false }
    )
  })

  it('starts on the side rail with the Magenta accent', () => {
    expect(useThemeStore.getInitialState().nav).toBe('rail')
    expect(useThemeStore.getInitialState().color).toBe('magenta')
  })

  it('switches the navigation style in Analyze mode too', () => {
    useThemeStore.setState({ appMode: 'analyzer' })
    useThemeStore.getState().setNav('top')
    expect(useThemeStore.getState().nav).toBe('top')
  })

  it('still refuses an accent change in Analyze mode', () => {
    useThemeStore.setState({ appMode: 'analyzer' })
    useThemeStore.getState().setColor('violet')
    expect(useThemeStore.getState().color).toBe('magenta')
  })

  it('applies an accent in Live mode', () => {
    useThemeStore.getState().setColor('violet')
    expect(useThemeStore.getState().color).toBe('violet')
    expect(document.documentElement.getAttribute('data-theme')).toBe('violet')
  })
})

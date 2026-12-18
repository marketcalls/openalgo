import { type AppMode, type ThemeMode, useThemeStore } from '@/stores/themeStore'

/** Whether the page is drawn dark: dark mode, or Analyzer mode, whose palette is always dark. */
export function isDarkTheme(state: { mode?: ThemeMode; appMode?: AppMode }): boolean {
  return state.mode === 'dark' || state.appMode === 'analyzer'
}

/** True while the page is drawn dark, for anything that picks its own colours. */
export function useIsDarkTheme(): boolean {
  return useThemeStore(isDarkTheme)
}

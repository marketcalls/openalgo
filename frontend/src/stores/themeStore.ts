import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type ThemeMode = 'light' | 'dark' | 'emerald' | 'cobalt'
export type AppMode = 'live' | 'analyzer'
export type ThemeColor =
  | 'zinc'
  | 'slate'
  | 'stone'
  | 'gray'
  | 'neutral'
  | 'red'
  | 'rose'
  | 'orange'
  | 'amber'
  | 'green'
  | 'emerald'
  | 'teal'
  | 'cyan'
  | 'blue'
  | 'indigo'
  | 'yellow'
  | 'violet'

// Event emitter for mode changes
type ModeChangeCallback = (newMode: AppMode) => void
const modeChangeListeners: Set<ModeChangeCallback> = new Set()

export const onModeChange = (callback: ModeChangeCallback): (() => void) => {
  modeChangeListeners.add(callback)
  return () => {
    modeChangeListeners.delete(callback)
  }
}

const notifyModeChange = (newMode: AppMode) => {
  modeChangeListeners.forEach((cb) => cb(newMode))
}

interface ThemeStore {
  mode: ThemeMode
  color: ThemeColor
  customPrimary: string | null
  customBg: string | null
  appMode: AppMode
  isTogglingMode: boolean

  setMode: (mode: ThemeMode) => void
  setColor: (color: ThemeColor) => void
  setCustomColors: (colors: { primary?: string | null; bg?: string | null }) => void
  setAppMode: (appMode: AppMode) => void
  toggleMode: () => void
  toggleAppMode: () => Promise<{ success: boolean; message?: string }>
  syncAppMode: () => Promise<void>
}

export function nextThemeMode(mode: ThemeMode): ThemeMode {
  if (mode === 'light') return 'dark'
  if (mode === 'dark') return 'emerald'
  if (mode === 'emerald') return 'cobalt'
  return 'light'
}

export function themeModeToggleLabel(mode: ThemeMode): string {
  if (mode === 'light') return 'Switch to dark mode'
  if (mode === 'dark') return 'Switch to obsidian green mode'
  if (mode === 'emerald') return 'Switch to midnight blue mode'
  return 'Switch to light mode'
}

export function isDarkLikeTheme(mode: ThemeMode, appMode: AppMode = 'live'): boolean {
  return appMode === 'analyzer' || mode === 'dark' || mode === 'emerald' || mode === 'cobalt'
}

export function applyDocumentTheme(mode: ThemeMode, appMode: AppMode, color?: ThemeColor): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.classList.remove('analyzer', 'sandbox', 'dark', 'emerald', 'cobalt')
  if (appMode === 'analyzer') {
    root.classList.add('analyzer')
  } else if (mode === 'dark') {
    root.classList.add('dark')
  } else if (mode === 'emerald') {
    root.classList.add('dark', 'emerald')
  } else if (mode === 'cobalt') {
    root.classList.add('dark', 'cobalt')
  }
  if (color) {
    root.setAttribute('data-theme', color)
  }
}

export function applyCustomThemeColors(primary: string | null, bg: string | null): void {
  if (typeof document === 'undefined') return
  const style = document.documentElement.style
  if (primary) {
    style.setProperty('--primary', primary)
    style.setProperty('--ring', primary)
  } else {
    style.removeProperty('--primary')
    style.removeProperty('--ring')
  }
  if (bg) {
    style.setProperty('--background', bg)
  } else {
    style.removeProperty('--background')
  }
}

export const useThemeStore = create<ThemeStore>()(
  persist(
    (set, get) => ({
      mode: 'light',
      color: 'zinc',
      customPrimary: null,
      customBg: null,
      appMode: 'live',
      isTogglingMode: false,

      setMode: (mode) => {
        // Only allow theme change in live mode
        if (get().appMode !== 'live') return

        set({ mode })
        applyDocumentTheme(mode, get().appMode)
      },

      setColor: (color) => {
        // Only allow color change in live mode
        if (get().appMode !== 'live') return

        set({ color, customPrimary: null })
        applyCustomThemeColors(null, get().customBg)
        if (typeof document !== 'undefined') {
          document.documentElement.setAttribute('data-theme', color)
        }
      },

      setCustomColors: ({ primary, bg }) => {
        if (get().appMode !== 'live') return
        const nextPrimary = primary !== undefined ? primary : get().customPrimary
        const nextBg = bg !== undefined ? bg : get().customBg
        set({ customPrimary: nextPrimary, customBg: nextBg })
        applyCustomThemeColors(nextPrimary, nextBg)
      },

      setAppMode: (appMode) => {
        const previousMode = get().appMode
        set({ appMode })
        applyDocumentTheme(get().mode, appMode)
        // Notify listeners if mode changed
        if (previousMode !== appMode) {
          notifyModeChange(appMode)
        }
      },

      toggleMode: () => {
        // Only allow toggle in live mode
        if (get().appMode !== 'live') return

        const newMode = nextThemeMode(get().mode)
        set({ mode: newMode })
        applyDocumentTheme(newMode, get().appMode)
      },

      // Toggle app mode via backend API
      toggleAppMode: async (): Promise<{ success: boolean; message?: string }> => {
        if (get().isTogglingMode) return { success: false, message: 'Already toggling' }

        set({ isTogglingMode: true })
        try {
          // First fetch CSRF token
          const csrfResponse = await fetch('/auth/csrf-token', {
            credentials: 'include',
          })
          // Without a token the switch would be refused for a reason the
          // trader cannot see, so stop here with one they can act on.
          if (!csrfResponse.ok) {
            return {
              success: false,
              message: 'Could not switch mode. Refresh the page and try again.',
            }
          }
          const csrfData = await csrfResponse.json()

          const response = await fetch('/auth/analyzer-toggle', {
            method: 'POST',
            credentials: 'include',
            headers: {
              'Content-Type': 'application/json',
              'X-CSRFToken': csrfData.csrf_token,
            },
          })

          const data = await response.json()

          if (response.ok && data.status === 'success') {
            const newMode: AppMode = data.data.analyze_mode ? 'analyzer' : 'live'
            get().setAppMode(newMode)
            return { success: true, message: data.data.message }
          } else {
            return { success: false, message: data.message || 'Failed to toggle mode' }
          }
        } catch (_error) {
          return { success: false, message: 'Network error' }
        } finally {
          set({ isTogglingMode: false })
        }
      },

      // Sync app mode from backend
      syncAppMode: async () => {
        try {
          const response = await fetch('/auth/analyzer-mode', {
            credentials: 'include',
          })

          if (response.ok) {
            const data = await response.json()
            if (data.status === 'success') {
              const backendMode: AppMode = data.data.analyze_mode ? 'analyzer' : 'live'
              const currentMode = get().appMode
              if (currentMode !== backendMode) {
                get().setAppMode(backendMode)
              }
            }
            // If backend returns error status but response.ok, keep current appMode
          }
          // If request fails (401, etc.) - user is logged out, keep current appMode
          // This preserves the theme across logout for visual continuity
        } catch (_error) {
          // On error, keep current appMode - preserves theme across logout
        }
      },
    }),
    {
      name: 'openalgo-theme',
      partialize: (state) => ({
        mode: state.mode,
        color: state.color,
        appMode: state.appMode, // Persist appMode for visual continuity across logout
      }),
      onRehydrateStorage: () => (state) => {
        // Apply theme on rehydration
        if (state) {
          applyDocumentTheme(state.mode, state.appMode, state.color)
        }
      },
    }
  )
)

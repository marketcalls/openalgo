import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { render } from '@testing-library/react'
import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { DASHBOARD_THEME } from '@/lib/agent/dashboardTheme'
import { useThemeStore } from '@/stores/themeStore'
import { DashboardChart } from './DashboardChart'

type Theme = Record<string, string>

/** @openuidev/dashboard-library 1.1.1 does not export its default themes, so they are read from its build. */
const DEFAULTS_FILE = path.join(
  path.dirname(createRequire(import.meta.url).resolve('@openuidev/dashboard-library')),
  'components',
  'ThemeProvider',
  'defaultThemes.mjs'
)

const MARKS = [
  ...[1, 2, 3, 4, 5, 6, 7, 8].map((step) => `series${step}`),
  'mutedMark',
  ...[1, 2, 3, 4, 5, 6, 7, 8, 9].flatMap((step) => [`seq${step}`, `div${step}`]),
  'good',
  'goodMark',
  'bad',
  'badMark',
  'warningMark',
]

const DONUT =
  'root = Dashboard([Section("", [Row([Card("Holders", [Donut(["A", "B", "C"], [3, 2, 1])], "full")])])])'

let defaults: { light: Theme; dark: Theme }

beforeAll(async () => {
  const module = await import(/* @vite-ignore */ pathToFileURL(DEFAULTS_FILE).href)
  defaults = { light: module.defaultLightTheme, dark: module.defaultDarkTheme }
})

afterEach(() => useThemeStore.setState({ mode: 'light', appMode: 'live' }))

/** The CSS variables a ThemeProvider writes, by name. */
function variables(container: HTMLElement): Map<string, string> {
  const holder = container.querySelector<HTMLElement>('[data-dashboard-mode]')
  const found = new Map<string, string>()
  const style = holder?.style
  for (let at = 0; style && at < style.length; at++) {
    const name = style.item(at)
    found.set(name, style.getPropertyValue(name).trim())
  }
  return found
}

function referenceVariables(mode: 'light' | 'dark'): Map<string, string> {
  const { container, unmount } = render(
    <ThemeProvider mode={mode}>
      <Renderer response={DONUT} library={library} />
    </ThemeProvider>
  )
  const found = variables(container)
  unmount()
  return found
}

describe('a data view draws its marks in the dashboard library palette', () => {
  it.each([
    ['light', 'light', 'live'],
    ['dark', 'dark', 'live'],
    ['dark', 'light', 'analyzer'],
  ] as const)('%s palette, in %s %s mode', (palette, mode, appMode) => {
    useThemeStore.setState({ mode, appMode })
    const reference = referenceVariables(palette)
    const { container } = render(<DashboardChart markup={DONUT} onError={() => {}} />)
    const ours = variables(container)

    expect(reference.get('--openui-dashboard-series-1')).toBe(defaults[palette].series1)
    for (const mark of MARKS) {
      const name = [...reference.keys()].find(
        (key) =>
          reference.get(key) === defaults[palette][mark] &&
          key.replace(/-/g, '').toLowerCase().endsWith(mark.toLowerCase())
      )
      expect(name, `${mark} is written by the library`).toBeDefined()
      expect(ours.get(name ?? ''), mark).toBe(defaults[palette][mark])
    }
    const surfaces = Object.keys(DASHBOARD_THEME).length
    const differing = [...reference].filter(([key, value]) => ours.get(key) !== value)
    expect(differing).toHaveLength(surfaces)
  })
})

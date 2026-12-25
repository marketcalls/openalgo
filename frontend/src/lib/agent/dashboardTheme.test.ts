import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { DASHBOARD_THEME } from './dashboardTheme'

const STYLES = readFileSync(path.resolve(__dirname, '../../index.css'), 'utf-8')

/** The declarations of one theme block written at the top level of the stylesheet. */
function block(selector: string): Map<string, string> {
  const escaped = selector.replace('.', '\\.')
  const found = new RegExp(`^${escaped} \\{([^}]*)\\}`, 'm').exec(STYLES)
  expect(found, `${selector} block`).not.toBeNull()
  const declarations = new Map<string, string>()
  for (const line of (found?.[1] ?? '').split(';')) {
    const [name, ...value] = line.split(':')
    if (name.trim().startsWith('--')) declarations.set(name.trim(), value.join(':').trim())
  }
  return declarations
}

describe('the dashboard theme', () => {
  it('names only surfaces and text, so every mark keeps the library palette', () => {
    expect(Object.keys(DASHBOARD_THEME).sort()).toEqual(
      ['border', 'grid', 'ink', 'inkMuted', 'inkSecondary', 'page', 'surface'].sort()
    )
  })

  it('keeps two ink levels and a grid lighter than the border', () => {
    expect(DASHBOARD_THEME.inkSecondary).toBe(
      'color-mix(in srgb, var(--foreground) 64%, transparent)'
    )
    expect(DASHBOARD_THEME.inkMuted).toBe('color-mix(in srgb, var(--foreground) 52%, transparent)')
    expect(DASHBOARD_THEME.grid).not.toBe(DASHBOARD_THEME.border)
    expect(DASHBOARD_THEME.grid).toContain('var(--border)')
  })

  it.each([
    ':root',
    '.dark',
    '.analyzer',
  ])('names only tokens that are a whole colour in %s, alone or mixed', (selector) => {
    const declared = block(selector)
    const named = Object.values(DASHBOARD_THEME).flatMap((value) =>
      [...(value ?? '').matchAll(/var\([^)]*\)/g)].map((match) => match[0])
    )

    expect(named.length).toBeGreaterThan(0)
    for (const value of named) {
      const name = /^var\((--[a-z0-9-]+)\)$/.exec(value ?? '')?.[1]
      expect(name, `${value} is a token used as it is`).toBeDefined()
      expect(declared.get(name ?? ''), `${name} in ${selector}`).toMatch(/^oklch\(/)
    }
  })
})

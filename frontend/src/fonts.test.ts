import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * The two families ship inside the app because the content security policy
 * allows fonts from the app's own origin only (`font-src 'self'`). A font from a
 * CDN, or a face whose file is missing, fails without an error: the browser
 * quietly draws the fallback, so only a check on the stylesheet catches it.
 */
const SRC = __dirname
const STYLES = readFileSync(path.join(SRC, 'index.css'), 'utf-8')
const HTML = readFileSync(path.join(SRC, '..', 'index.html'), 'utf-8')

function faces(): string[] {
  return [...STYLES.matchAll(/@font-face\s*\{([^}]*)\}/g)].map((match) => match[1])
}

function faceFor(family: string): string | undefined {
  return faces().find((body) => body.includes(`font-family: '${family}'`))
}

function themeValue(name: string): string | undefined {
  const theme = /@theme inline \{([^}]*)\}/.exec(STYLES)?.[1] ?? ''
  return new RegExp(`${name}:\\s*([^;]+);`).exec(theme)?.[1].trim()
}

describe('the self-hosted fonts', () => {
  it.each(['Mona Sans', 'Geist Mono'])('declares a swapping face for %s', (family) => {
    const face = faceFor(family)
    expect(face, `@font-face for ${family}`).toBeDefined()
    expect(face).toContain('font-display: swap')
  })

  it('loads every face from a file that ships with the app', () => {
    const urls = faces().flatMap((body) =>
      [...body.matchAll(/url\(['"]?([^'")]+)['"]?\)/g)].map((match) => match[1])
    )
    expect(urls.length).toBeGreaterThanOrEqual(2)
    for (const url of urls) {
      expect(url, `${url} is relative`).toMatch(/^\.\//)
      expect(existsSync(path.join(SRC, url)), `${url} exists`).toBe(true)
    }
  })

  it('never asks another origin for a font', () => {
    for (const text of [STYLES, HTML]) {
      expect(text).not.toMatch(/fonts\.googleapis|fonts\.gstatic/)
      expect(text).not.toMatch(/https?:\/\/[^\s'")]+\.woff2?/)
    }
  })

  it('maps the sans and mono utilities to the two families', () => {
    expect(themeValue('--font-sans')).toMatch(/^'Mona Sans',/)
    expect(themeValue('--font-mono')).toMatch(/^'Geist Mono',/)
  })

  it('lets Mona Sans narrow to 90% and widen to 112.5%, as the type scale uses', () => {
    expect(faceFor('Mona Sans')).toContain('font-stretch: 75% 125%')
  })
})

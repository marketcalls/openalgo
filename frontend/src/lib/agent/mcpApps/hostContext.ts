// Partly ported from OpenMausBot (src/components/app/app-host-context.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: mapped to OpenAlgo's theme tokens, with Analyze mode read as dark.

import type { AppDisplayMode, AppHostContext } from './bridge'

/**
 * The MCP Apps style variables, each from OpenAlgo's tokens. They are read
 * resolved from the live document, because a frame cannot see this
 * document's custom properties.
 */
const VARIABLES: ReadonlyArray<readonly [string, string]> = [
  ['--color-background-primary', 'var(--card)'],
  ['--color-background-secondary', 'var(--muted)'],
  ['--color-background-tertiary', 'var(--accent)'],
  ['--color-background-inverse', 'var(--foreground)'],
  ['--color-background-ghost', 'transparent'],
  ['--color-background-danger', 'color-mix(in oklch, var(--destructive) 13%, var(--card))'],
  ['--color-background-disabled', 'var(--muted)'],
  ['--color-text-primary', 'var(--foreground)'],
  ['--color-text-secondary', 'var(--muted-foreground)'],
  ['--color-text-tertiary', 'var(--muted-foreground)'],
  ['--color-text-inverse', 'var(--background)'],
  ['--color-text-danger', 'var(--destructive)'],
  ['--color-text-disabled', 'var(--muted-foreground)'],
  ['--color-text-ghost', 'var(--muted-foreground)'],
  ['--color-border-primary', 'var(--border)'],
  ['--color-border-secondary', 'var(--border)'],
  ['--color-border-tertiary', 'var(--border)'],
  ['--color-border-inverse', 'var(--background)'],
  ['--color-border-ghost', 'transparent'],
  ['--color-border-danger', 'var(--destructive)'],
  ['--color-border-disabled', 'var(--border)'],
  ['--color-ring-primary', 'var(--ring)'],
  ['--color-ring-secondary', 'var(--border)'],
  ['--color-ring-inverse', 'var(--background)'],
  ['--color-ring-danger', 'var(--destructive)'],
  ['--font-sans', 'ui-sans-serif, system-ui, sans-serif'],
  ['--font-mono', 'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace'],
  ['--font-weight-normal', '400'],
  ['--font-weight-medium', '500'],
  ['--font-weight-semibold', '600'],
  ['--font-weight-bold', '600'],
  ['--font-text-xs-size', '12px'],
  ['--font-text-xs-line-height', '16px'],
  ['--font-text-sm-size', '13px'],
  ['--font-text-sm-line-height', '18px'],
  ['--font-text-md-size', '14px'],
  ['--font-text-md-line-height', '20px'],
  ['--font-text-lg-size', '16px'],
  ['--font-text-lg-line-height', '24px'],
  ['--font-heading-xs-size', '14px'],
  ['--font-heading-xs-line-height', '20px'],
  ['--font-heading-sm-size', '16px'],
  ['--font-heading-sm-line-height', '24px'],
  ['--font-heading-md-size', '18px'],
  ['--font-heading-md-line-height', '28px'],
  ['--font-heading-lg-size', '24px'],
  ['--font-heading-lg-line-height', '32px'],
  ['--border-radius-xs', '4px'],
  ['--border-radius-sm', '6px'],
  ['--border-radius-md', '8px'],
  ['--border-radius-lg', '12px'],
  ['--border-radius-xl', '16px'],
  ['--border-radius-full', '9999px'],
  ['--border-width-regular', '1px'],
]

const TOKEN = /var\((--[\w-]+)\)/g

/** A variable whose token this document does not define is left out, so the view's own default applies. */
export function appStyleVariables(
  root: Element | null = typeof document === 'undefined' ? null : document.documentElement
): Record<string, string> {
  const style = root && typeof getComputedStyle === 'function' ? getComputedStyle(root) : null
  const out: Record<string, string> = {}
  for (const [name, css] of VARIABLES) {
    let missing = false
    const value = css.replace(TOKEN, (_whole, token: string) => {
      const resolved = style?.getPropertyValue(token).trim() ?? ''
      if (!resolved) missing = true
      return resolved
    })
    if (!missing) out[name] = value.replace(/\s+/g, ' ').trim()
  }
  return out
}

/** Dark in the dark theme and in Analyze mode, which is a dark palette of its own. */
export function appTheme(
  root: Element | null = typeof document === 'undefined' ? null : document.documentElement
): 'light' | 'dark' {
  const classes = root?.classList
  return classes?.contains('dark') || classes?.contains('analyzer') ? 'dark' : 'light'
}

export function appThemeContext(): Pick<AppHostContext, 'theme' | 'styles'> {
  return { theme: appTheme(), styles: { variables: appStyleVariables() } }
}

/** The tallest an inline view grows: 70 percent of the window, at most 720px. */
export function appMaxHeight(): number {
  const viewport =
    typeof window !== 'undefined' && window.innerHeight > 0 ? window.innerHeight : 1_000
  return Math.max(80, Math.round(Math.min(720, viewport * 0.7)))
}

function matches(query: string): boolean {
  try {
    return typeof matchMedia === 'function' && matchMedia(query).matches
  } catch {
    return false
  }
}

export function appDimensions(
  mode: AppDisplayMode,
  box: { width: number; height: number }
): NonNullable<AppHostContext['containerDimensions']> {
  const width = Math.round(box.width)
  return mode === 'fullscreen'
    ? { width, height: Math.round(box.height) }
    : { width, maxHeight: appMaxHeight() }
}

export function appHostContext(args: {
  mode: AppDisplayMode
  box: { width: number; height: number }
}): AppHostContext {
  let timeZone: string | undefined
  try {
    timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone
  } catch {
    timeZone = undefined
  }
  return {
    ...appThemeContext(),
    displayMode: args.mode,
    availableDisplayModes: ['inline', 'fullscreen'],
    containerDimensions: appDimensions(args.mode, args.box),
    locale: typeof navigator !== 'undefined' ? navigator.language : 'en-IN',
    ...(timeZone ? { timeZone } : {}),
    platform: 'web',
    deviceCapabilities: {
      touch:
        matches('(pointer: coarse)') ||
        (typeof navigator !== 'undefined' && navigator.maxTouchPoints > 0),
      hover: matches('(hover: hover)'),
    },
    userAgent: 'OpenAlgo',
  }
}

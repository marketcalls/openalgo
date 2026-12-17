/**
 * The Intelligent UI library's design tokens, as CSS values, for the parts of
 * a view OpenAlgo draws itself: the market cards and the Sources line.
 *
 * @openuidev/intelligent-ui-library 0.0.6 does not export its tokens
 * (src/shared/tokens.ts), so the ones used here are written out the same way:
 * each reads the variables its ThemeProvider writes around a view, then
 * react-components' variables, then react-components' light default.
 */

import type { CSSProperties } from 'react'

const INK = 'var(--openui-intelligent-ink, var(--openui-text-neutral-primary, oklch(0.097 0 0)))'

export const viewTokens = {
  font: 'var(--openui-intelligent-font, var(--openui-font-body, "Inter", sans-serif))',
  ink: INK,
  canvas: 'var(--openui-intelligent-canvas, var(--openui-foreground, oklch(0.994 0 89.876)))',
  muted:
    'var(--openui-intelligent-muted, var(--openui-text-neutral-secondary, oklch(0.097 0 0 / 0.6)))',
  surface: `var(--openui-intelligent-surface, color-mix(in srgb, ${INK} 4%, transparent))`,
  border: `var(--openui-intelligent-border, color-mix(in srgb, ${INK} 8%, transparent))`,
  success:
    'var(--openui-intelligent-success, var(--openui-text-success-primary, oklch(0.448 0.108 151.328)))',
  warning:
    'var(--openui-intelligent-warning, var(--openui-text-alert-primary, oklch(0.476 0.103 61.907)))',
  danger:
    'var(--openui-intelligent-danger, var(--openui-text-danger-primary, oklch(0.505 0.19 27.518)))',
  info: `var(--openui-intelligent-info, ${INK})`,
  radiusLg: 'var(--openui-intelligent-radius-lg, 12px)',
  radiusXl: 'var(--openui-intelligent-radius-xl, 14px)',
} as const

/**
 * A view's surface in OpenAlgo's theme, for the library's ThemeProvider in
 * light and dark alike: each is a variable the app's theme (light, dark or
 * Analyzer) sets. The chart colours are left at the library's own.
 */
export const VIEW_SURFACE = {
  intelligentCanvas: 'var(--card)',
  intelligentInk: 'var(--foreground)',
  intelligentMuted: 'var(--muted-foreground)',
  intelligentBorder: 'var(--border)',
  textNeutralPrimary: 'var(--foreground)',
  textNeutralSecondary: 'var(--muted-foreground)',
} as const

/**
 * The library's six chart colours (intelligentChart1 to 6), in series order:
 * the variable its ThemeProvider writes, then its default.
 * @openuidev/intelligent-ui-library 0.0.6 does not export its themes, so the
 * defaults are written out; `OpenUiViz.test.tsx` checks them against the
 * colours its Chart draws.
 */
export const CHART_COLOURS: readonly string[] = [
  '#0285ff',
  '#00a67d',
  '#8b5cf6',
  '#f4a340',
  '#e46d91',
  '#4b9ca6',
].map((hex, index) => `var(--openui-intelligent-chart-${index + 1}, ${hex})`)

const shades = (family: string, steps: number[], value: string) =>
  Object.fromEntries(steps.map((step) => [`--color-${family}-${step}`, value]))

/**
 * The app's theme variables and the palette shades the market cards use, set
 * to the library's tokens, so a card drawn with the app's classes inside a
 * view takes the library's colours, type and radius.
 */
export const MARKET_SCOPE_STYLE = {
  '--foreground': viewTokens.ink,
  '--card-foreground': viewTokens.ink,
  '--popover-foreground': viewTokens.ink,
  '--muted-foreground': viewTokens.muted,
  '--border': viewTokens.border,
  '--input': viewTokens.border,
  '--card': viewTokens.canvas,
  '--background': viewTokens.canvas,
  '--popover': viewTokens.canvas,
  '--muted': viewTokens.surface,
  '--accent': viewTokens.surface,
  '--secondary': viewTokens.surface,
  '--radius': viewTokens.radiusLg,
  ...shades('emerald', [400, 500, 600], viewTokens.success),
  ...shades('red', [400, 500, 600], viewTokens.danger),
  ...shades('amber', [400, 500, 600, 700], viewTokens.warning),
  ...shades('sky', [500], viewTokens.info),
  fontFamily: viewTokens.font,
  color: viewTokens.ink,
} as CSSProperties

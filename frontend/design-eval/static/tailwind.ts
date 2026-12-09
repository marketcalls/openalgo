export type UtilityKind =
  | 'fontSize'
  | 'fontWeight'
  | 'fontFamily'
  | 'lineHeight'
  | 'spacing'
  | 'radius'
  | 'shadow'
  | 'colour'
  | 'zIndex'
  | 'motion'
  | 'tabular'
  | 'other'

export type ColourSource = 'token' | 'palette' | 'arbitrary' | 'keyword'

export interface Utility {
  raw: string
  base: string
  variants: string[]
  kind: UtilityKind
  arbitrary: boolean
  px?: number
  name?: string
  colour?: { source: ColourSource; name: string; hue?: string }
}

const FONT_SIZE_PX: Record<string, number> = {
  xs: 12,
  sm: 14,
  base: 16,
  lg: 18,
  xl: 20,
  '2xl': 24,
  '3xl': 30,
  '4xl': 36,
  '5xl': 48,
  '6xl': 60,
  '7xl': 72,
  '8xl': 96,
  '9xl': 128,
}

const WEIGHTS: Record<string, number> = {
  thin: 100,
  extralight: 200,
  light: 300,
  normal: 400,
  medium: 500,
  semibold: 600,
  bold: 700,
  extrabold: 800,
  black: 900,
}

export const PALETTE_HUES = [
  'slate',
  'gray',
  'zinc',
  'neutral',
  'stone',
  'red',
  'orange',
  'amber',
  'yellow',
  'lime',
  'green',
  'emerald',
  'teal',
  'cyan',
  'sky',
  'blue',
  'indigo',
  'violet',
  'purple',
  'fuchsia',
  'pink',
  'rose',
] as const

const COLOUR_PREFIX =
  /^(bg|text|border|border-[xytrblse]|ring|ring-offset|outline|fill|stroke|from|via|to|divide|decoration|accent|caret|placeholder|shadow|inset-shadow)-(.+)$/

const SPACING_PREFIX =
  /^-?(p|px|py|pt|pr|pb|pl|ps|pe|m|mx|my|mt|mr|mb|ml|ms|me|gap|gap-x|gap-y|space-x|space-y)-(.+)$/

const LENGTH = /^(-?\d+(?:\.\d+)?)(px|rem|em)?$/

function lengthPx(value: string): number | undefined {
  const match = LENGTH.exec(value)
  if (!match) return undefined
  const amount = Number(match[1])
  const unit = match[2] ?? 'px'
  if (unit === 'px') return amount
  return amount * 16
}

/** Splits `md:hover:!-mt-2` into its variants and the utility `-mt-2`, keeping brackets whole. */
export function splitVariants(token: string): { variants: string[]; base: string } {
  const parts: string[] = []
  let depth = 0
  let current = ''
  for (const char of token) {
    if (char === '[' || char === '(') depth += 1
    if (char === ']' || char === ')') depth -= 1
    if (char === ':' && depth === 0) {
      parts.push(current)
      current = ''
      continue
    }
    current += char
  }
  let base = current
  if (base.startsWith('!')) base = base.slice(1)
  if (base.endsWith('!')) base = base.slice(0, -1)
  return { variants: parts, base }
}

function stripOpacity(value: string): string {
  if (value.startsWith('[')) return value
  const slash = value.indexOf('/')
  return slash === -1 ? value : value.slice(0, slash)
}

function classifyColour(
  value: string,
  semantic: ReadonlySet<string>
): Utility['colour'] | undefined {
  const bare = stripOpacity(value)
  if (bare.startsWith('[')) {
    const inner = bare.slice(1, -1)
    if (/^(#|rgb|hsl|oklch|oklab|lab|color|var\(--)/.test(inner) || inner.startsWith('color:')) {
      return { source: 'arbitrary', name: inner }
    }
    return undefined
  }
  if (['black', 'white', 'transparent', 'current', 'inherit', 'currentColor'].includes(bare)) {
    return { source: 'keyword', name: bare }
  }
  const palette = /^([a-z]+)-(50|100|200|300|400|500|600|700|800|900|950)$/.exec(bare)
  if (palette && (PALETTE_HUES as readonly string[]).includes(palette[1])) {
    return { source: 'palette', name: bare, hue: palette[1] }
  }
  if (semantic.has(bare)) return { source: 'token', name: bare }
  return undefined
}

/** Classifies one Tailwind class token; anything not recognised is `other`. */
export function classifyUtility(token: string, semantic: ReadonlySet<string>): Utility {
  const { variants, base } = splitVariants(token)
  const arbitrary = /\[[^\]]+\]/.test(base)
  const utility: Utility = { raw: token, base, variants, kind: 'other', arbitrary }

  const sizeMatch = /^text-(xs|sm|base|lg|xl|[2-9]xl)(?:\/.+)?$/.exec(base)
  if (sizeMatch)
    return { ...utility, kind: 'fontSize', name: sizeMatch[1], px: FONT_SIZE_PX[sizeMatch[1]] }
  const arbitrarySize = /^text-\[(?:length:)?(\d+(?:\.\d+)?(?:px|rem|em))\]$/.exec(base)
  if (arbitrarySize)
    return { ...utility, kind: 'fontSize', name: base, px: lengthPx(arbitrarySize[1]) }

  const weight = /^font-(thin|extralight|light|normal|medium|semibold|bold|extrabold|black)$/.exec(
    base
  )
  if (weight) return { ...utility, kind: 'fontWeight', name: weight[1], px: WEIGHTS[weight[1]] }
  const arbitraryWeight = /^font-\[(\d{3})\]$/.exec(base)
  if (arbitraryWeight)
    return { ...utility, kind: 'fontWeight', name: base, px: Number(arbitraryWeight[1]) }
  if (/^font-(sans|serif|mono|\[.+\])$/.test(base))
    return { ...utility, kind: 'fontFamily', name: base }

  if (/^leading-(.+)$/.test(base)) return { ...utility, kind: 'lineHeight', name: base }
  if (base === 'tabular-nums') return { ...utility, kind: 'tabular', name: base }

  const spacing = SPACING_PREFIX.exec(base)
  if (spacing) {
    const value = spacing[2]
    if (value === 'auto' || value === 'reverse') return utility
    if (value === 'px') return { ...utility, kind: 'spacing', name: base, px: 1 }
    if (/^\d+(\.\d+)?$/.test(value))
      return { ...utility, kind: 'spacing', name: base, px: Number(value) * 4 }
    const bracket = /^\[(.+)\]$/.exec(value)
    if (bracket) return { ...utility, kind: 'spacing', name: base, px: lengthPx(bracket[1]) }
    return utility
  }

  const radius =
    /^rounded(?:-(?:t|r|b|l|tl|tr|br|bl|s|e|ss|se|es|ee))?(?:-(none|xs|sm|md|lg|xl|2xl|3xl|4xl|full|\[.+\]))?$/.exec(
      base
    )
  if (radius) return { ...utility, kind: 'radius', name: radius[1] ?? 'DEFAULT' }

  const shadow = /^shadow(?:-(2xs|xs|sm|md|lg|xl|2xl|inner|none|\[.+\]))?$/.exec(base)
  if (shadow) return { ...utility, kind: 'shadow', name: shadow[1] ?? 'DEFAULT' }

  const z = /^-?z-(\d+|auto|\[.+\])$/.exec(base)
  if (z) {
    const value = z[1].replace(/[[\]]/g, '')
    return {
      ...utility,
      kind: 'zIndex',
      name: base,
      px: value === 'auto' ? undefined : Number(value),
    }
  }

  if (/^(animate|transition|duration|ease|delay)(-.+)?$/.test(base)) {
    const ms = /^(duration|delay)-(\d+)$/.exec(base)
    return { ...utility, kind: 'motion', name: base, px: ms ? Number(ms[2]) : undefined }
  }

  const colourMatch = COLOUR_PREFIX.exec(base)
  if (colourMatch) {
    const colour = classifyColour(colourMatch[2], semantic)
    if (colour) return { ...utility, kind: 'colour', name: base, colour }
  }
  return utility
}

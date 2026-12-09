import type { FileFacts } from './scan.ts'
import type { Utility } from './tailwind.ts'

export interface Standard {
  typeScalePx: number[]
  displaySizesPx: number[]
  displayRoutes: string[]
  minFontPx: number
  weights: number[]
  spacingPx: number[]
  radiiPx: number[]
  zIndex: number[]
  motionMs: { min: number; max: number }
  paletteRoles: Record<string, string | null>
}

export interface Violations {
  arbitrary: number
  hexColours: number
  rawPalette: number
  rawPaletteWithToken: number
  fontSizeOffScale: number
  fontSizeBelowMin: number
  weightOffScale: number
  radiusOffScale: number
  shadowOffScale: number
  spacingOffScale: number
  zIndexOffScale: number
  motionOffRange: number
  rawClickables: number
  tablesWithoutTabular: number
  colourOnlyPnl: number
}

const RADIUS_NAMES_ON_SCALE = new Set(['none', 'sm', 'md', 'lg', 'xl', 'full', 'DEFAULT'])
const SHADOW_NAMES_ON_SCALE = new Set(['none', 'xs', 'sm', 'md', 'lg', 'DEFAULT'])

export function emptyViolations(): Violations {
  return {
    arbitrary: 0,
    hexColours: 0,
    rawPalette: 0,
    rawPaletteWithToken: 0,
    fontSizeOffScale: 0,
    fontSizeBelowMin: 0,
    weightOffScale: 0,
    radiusOffScale: 0,
    shadowOffScale: 0,
    spacingOffScale: 0,
    zIndexOffScale: 0,
    motionOffRange: 0,
    rawClickables: 0,
    tablesWithoutTabular: 0,
    colourOnlyPnl: 0,
  }
}

function bracketPx(utility: Utility): number | undefined {
  const match = /\[(\d+(?:\.\d+)?)(px|rem)\]/.exec(utility.base)
  if (!match) return undefined
  return match[2] === 'rem' ? Number(match[1]) * 16 : Number(match[1])
}

/** Whether a font size utility is on the type scale, display sizes counting only on display routes. */
export function fontSizeOnScale(
  px: number | undefined,
  standard: Standard,
  displayAllowed: boolean
): boolean {
  if (px === undefined) return false
  if (standard.typeScalePx.includes(px)) return true
  return displayAllowed && standard.displaySizesPx.includes(px)
}

export function utilityViolations(
  utility: Utility,
  standard: Standard,
  displayAllowed: boolean
): Partial<Violations> {
  const found: Partial<Violations> = {}
  if (utility.arbitrary) found.arbitrary = 1
  switch (utility.kind) {
    case 'fontSize':
      if (!fontSizeOnScale(utility.px, standard, displayAllowed)) found.fontSizeOffScale = 1
      if (utility.px !== undefined && utility.px < standard.minFontPx) found.fontSizeBelowMin = 1
      break
    case 'fontWeight':
      if (utility.px === undefined || !standard.weights.includes(utility.px))
        found.weightOffScale = 1
      break
    case 'radius': {
      const px = bracketPx(utility)
      const onScale = utility.arbitrary
        ? px !== undefined && standard.radiiPx.includes(px)
        : RADIUS_NAMES_ON_SCALE.has(utility.name ?? '')
      if (!onScale) found.radiusOffScale = 1
      break
    }
    case 'shadow':
      if (!SHADOW_NAMES_ON_SCALE.has(utility.name ?? '')) found.shadowOffScale = 1
      break
    case 'spacing':
      if (utility.px === undefined || !standard.spacingPx.includes(Math.abs(utility.px)))
        found.spacingOffScale = 1
      break
    case 'zIndex':
      if (utility.px !== undefined && !standard.zIndex.includes(utility.px))
        found.zIndexOffScale = 1
      break
    case 'motion':
      if (
        /^duration-\d+$/.test(utility.base) &&
        utility.px !== undefined &&
        utility.px !== 0 &&
        (utility.px < standard.motionMs.min || utility.px > standard.motionMs.max)
      ) {
        found.motionOffRange = 1
      }
      break
    case 'colour':
      if (utility.colour?.source === 'palette') {
        found.rawPalette = 1
        if (utility.colour.hue && standard.paletteRoles[utility.colour.hue])
          found.rawPaletteWithToken = 1
      }
      break
    default:
      break
  }
  return found
}

function add(into: Violations, from: Partial<Violations>): void {
  for (const key of Object.keys(from) as (keyof Violations)[]) into[key] += from[key] ?? 0
}

/** Counts every violation in one file's facts against the standard. */
export function fileViolations(
  facts: FileFacts,
  standard: Standard,
  displayAllowed: boolean
): Violations {
  const total = emptyViolations()
  for (const utility of facts.utilities)
    add(total, utilityViolations(utility, standard, displayAllowed))
  total.hexColours = facts.hexColours.length
  total.rawClickables = facts.rawButtons + facts.nonSemanticClickables
  total.tablesWithoutTabular = facts.tables > 0 && !facts.tabularNums ? facts.tables : 0
  total.colourOnlyPnl = facts.explicitSign ? 0 : facts.colourBySign
  return total
}

export function sumViolations(list: Violations[]): Violations {
  const total = emptyViolations()
  for (const item of list) add(total, item)
  return total
}

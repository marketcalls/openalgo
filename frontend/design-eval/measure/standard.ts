import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

/** The measurable part of DESIGN.md, read from standard.json. */
export interface Standard {
  widths: number[]
  viewportHeight: number
  touchMaxWidth: number
  typeScalePx: number[]
  displaySizesPx: number[]
  displayRoutes: string[]
  minFontPx: number
  maxDistinctSizesPerView: number
  weights: number[]
  lineHeight: { minRatio: number; maxRatio: number; proseMinRatio: number }
  fontFamilies: { sans: string[]; mono: string[] }
  spacingPx: number[]
  radiiPx: number[]
  shadows: Record<string, number[][]>
  zIndex: number[]
  motionMs: { min: number; max: number; reducedFadeMax: number }
  targets: { minPx: number; touchPrimaryPx: number }
  contrast: { text: number; largeText: number; nonText: number; focus: number }
  largeTextPx: { regular: number; bold: number; boldWeight: number }
  proseMaxCh: number
  density: {
    viewport: { width: number; height: number }
    rowHeightPx: { compact: number; default: number; max: number }
  }
  iconSizesPx: number[]
  tokenOpacities: number[]
  semanticColours: string[]
  paletteRoles: Record<string, string | null>
}

const here = dirname(fileURLToPath(import.meta.url))

export function loadStandard(): Standard {
  return JSON.parse(readFileSync(join(here, '..', 'standard.json'), 'utf-8')) as Standard
}

/** Rule names, as DESIGN.md writes them in brackets. */
export const RULES = [
  'colour.token',
  'contrast.text',
  'contrast.non-text',
  'radius.scale',
  'shadow.scale',
  'layer.scale',
  'type.family',
  'type.min',
  'type.scale',
  'type.sizes-per-view',
  'type.weight',
  'type.leading',
  'type.measure',
  'number.tabular',
  'number.align',
  'pnl.sign',
  'space.scale',
  'layout.align',
  'layout.scroll',
  'layout.overflow',
  'layout.overlap',
  'density.rows',
  'component.signature',
  'action.primary',
  'target.min',
  'target.touch',
  'icon.size',
  'state.designed',
  'motion.duration',
  'motion.reduced',
  'focus.visible',
  'a11y.axe',
  'optionchain.mirror',
] as const

export type Rule = (typeof RULES)[number]

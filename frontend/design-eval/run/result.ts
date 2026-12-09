import type { RenderSamples } from '../measure/signature.ts'
import type { Box } from '../measure/snapshot.ts'
import type { Rule } from '../measure/standard.ts'
import type { RenderSpec } from './plan.ts'

/** One violation in one render, with every width it showed at. */
export interface RenderViolation {
  rule: Rule
  sel: string
  owners?: string[]
  detail: string
  box: Box
  widths: number[]
}

export interface AxeFinding {
  id: string
  impact: string | null
  help: string
  nodes: number
  targets: string[]
}

export interface VisualCheck {
  baseline: string
  status: 'compared' | 'written' | 'missing'
  ratio?: number
}

/** What one render found: written per render by the spec, read by the aggregate step. */
export interface RenderResult {
  spec: RenderSpec
  finalPath: string
  redirected: boolean
  boundary: boolean
  measured: boolean
  errors: string[]
  unmocked: string[]
  blocked: string[]
  widths: { width: number; elements: number; truncatedAt?: number }[]
  violations: RenderViolation[]
  signatures: RenderSamples[]
  axe: AxeFinding[]
  /** Each approved baseline of the page, at the widths and themes it was approved in. */
  visual: VisualCheck[]
  shots: string[]
  gallery?: string
  /** Whether the page was laid out in the pinned DejaVu faces rather than the system's fonts. */
  pinnedFonts: boolean
  ms: number
}

import { actionPrimary } from './actions.ts'
import { contrastNonText, contrastText } from './contrast.ts'
import { layoutAlign, layoutOverflow, layoutOverlap, layoutScroll } from './layout.ts'
import { motionDuration } from './motion.ts'
import { densityRows, numberAlign, numberTabular, pnlSign } from './numbers.ts'
import { optionChainMirror } from './optionchain.ts'
import { type SignatureSample, signatureSamples } from './signature.ts'
import type { Snapshot } from './snapshot.ts'
import { iconSize, spaceScale } from './spacing.ts'
import type { Standard } from './standard.ts'
import { type DesignedState, stateDesigned } from './states.ts'
import { targetMin, targetTouch } from './targets.ts'
import { colourToken, layerScale, radiusScale, shadowScale } from './tokens.ts'
import { Tree } from './tree.ts'
import {
  sizesPerView,
  typeFamily,
  typeLeading,
  typeMeasure,
  typeSizes,
  typeWeight,
} from './type.ts'
import type { RenderInput, Violation } from './violation.ts'

/** What the suite knows about the page being measured, beyond its snapshot. */
export interface PageFacts {
  state: DesignedState
  /** The page's states are designed and checked: a key page with state fixtures. */
  checkStates: boolean
  /** Rows a trading table must show at the density viewport; 0 when none. */
  minRows: number
  optionChain: boolean
}

const EVERY_RENDER = [
  colourToken,
  radiusScale,
  shadowScale,
  layerScale,
  typeSizes,
  sizesPerView,
  typeWeight,
  typeLeading,
  typeFamily,
  typeMeasure,
  spaceScale,
  iconSize,
  layoutScroll,
  layoutOverflow,
  layoutOverlap,
  layoutAlign,
  contrastText,
  contrastNonText,
  targetMin,
  targetTouch,
  numberTabular,
  numberAlign,
  pnlSign,
  actionPrimary,
  motionDuration,
]

export interface RenderMeasures {
  violations: Violation[]
  signatures: SignatureSample[]
}

/** Every per-render rule over one snapshot. */
export function measureRender(
  snapshot: Snapshot,
  standard: Standard,
  page: PageFacts
): RenderMeasures {
  const input: RenderInput = { snapshot, tree: new Tree(snapshot.elements), standard }
  const violations = EVERY_RENDER.flatMap((rule) => rule(input))
  if (page.checkStates) violations.push(...stateDesigned(input, page.state))
  const density = standard.density.viewport
  if (
    page.minRows > 0 &&
    page.state === 'loaded' &&
    snapshot.width === density.width &&
    snapshot.height === density.height
  ) {
    violations.push(...densityRows(input, page.minRows))
  }
  if (page.optionChain && page.state === 'loaded') violations.push(...optionChainMirror(input))
  return { violations, signatures: signatureSamples(input) }
}

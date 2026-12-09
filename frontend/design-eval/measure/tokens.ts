import { colourOf, type Rgba, sameRgb } from './colour.ts'
import type { ElementSnap } from './snapshot.ts'
import { near, type RenderInput, type Violation, violation } from './violation.ts'

export interface ShadowLayer {
  colour: Rgba | undefined
  x: number
  y: number
  blur: number
  spread: number
  inset: boolean
}

/** Splits a computed `box-shadow` into its layers, keeping commas inside colour functions. */
export function parseShadow(value: string): ShadowLayer[] {
  if (!value || value === 'none') return []
  const parts: string[] = []
  let depth = 0
  let current = ''
  for (const char of value) {
    if (char === '(') depth += 1
    if (char === ')') depth -= 1
    if (char === ',' && depth === 0) {
      parts.push(current)
      current = ''
    } else current += char
  }
  parts.push(current)
  return parts.map((raw) => {
    let text = raw.trim()
    const inset = /\binset\b/.test(text)
    text = text.replace(/\binset\b/, '').trim()
    const colourMatch =
      /([a-z-]+\([^)]*\)|#[0-9a-f]{3,8}\b|\btransparent\b|\bcurrentcolor\b)/i.exec(text)
    const colour = colourMatch ? colourOf(colourMatch[1]) : undefined
    const lengths = (colourMatch ? text.replace(colourMatch[1], '') : text)
      .trim()
      .split(/\s+/)
      .filter(Boolean)
      .map((item) => Number.parseFloat(item))
    const [x = 0, y = 0, blur = 0, spread = 0] = lengths
    return { colour, x, y, blur, spread, inset }
  })
}

/** Layers that paint something: not transparent and not all zero. */
export function paintedLayers(value: string): ShadowLayer[] {
  return parseShadow(value).filter(
    (layer) =>
      (layer.colour === undefined || layer.colour.a > 0) &&
      (layer.x || layer.y || layer.blur || layer.spread)
  )
}

export function isRing(layer: ShadowLayer): boolean {
  return layer.x === 0 && layer.y === 0 && layer.blur === 0 && layer.spread > 0
}

export interface Palette {
  colours: Rgba[]
  opacities: readonly number[]
}

export function palette(
  tokens: Record<string, string | null>,
  opacities: readonly number[]
): Palette {
  const colours: Rgba[] = []
  for (const value of Object.values(tokens)) {
    const colour = value ? colourOf(value) : undefined
    if (colour) colours.push(colour)
  }
  return { colours, opacities }
}

/** Whether a computed colour is a token, or a token at one of the allowed opacities. */
export function isTokenColour(colour: Rgba, tokens: Palette): boolean {
  if (colour.a <= 0.001) return true
  return tokens.colours.some(
    (token) =>
      sameRgb(colour, token) &&
      tokens.opacities.some((opacity) => Math.abs(token.a * opacity - colour.a) <= 0.02)
  )
}

function offToken(el: ElementSnap, tokens: Palette): string[] {
  const found: string[] = []
  const check = (what: string, value: string) => {
    const colour = colourOf(value)
    if (colour && !isTokenColour(colour, tokens)) found.push(`${what} ${value}`)
  }
  if (el.text) check('text', el.s.color)
  if (el.tag === 'svg') check('icon', el.s.color)
  check('background', el.s.bg)
  el.s.borderWidth.forEach((width, side) => {
    if (width > 0) check('border', el.s.borderColor[side])
  })
  if (el.s.outlineStyle !== 'none' && el.s.outlineWidth > 0) check('outline', el.s.outlineColor)
  return [...new Set(found)]
}

/** [colour.token] Every computed colour on the page is a token value at an allowed opacity. */
export function colourToken({ snapshot, standard }: RenderInput): Violation[] {
  const tokens = palette(snapshot.tokens, standard.tokenOpacities)
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (
      el.inChart ||
      el.tag === 'html' ||
      el.tag === 'body' ||
      el.tag === 'canvas' ||
      el.tag === 'img'
    )
      continue
    const off = offToken(el, tokens)
    if (off.length > 0) found.push(violation('colour.token', el, off.join('; ')))
  }
  return found
}

/** [radius.scale] Every corner is on the radius scale or rounds the whole short side. */
export function radiusScale({ snapshot, standard }: RenderInput): Violation[] {
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (el.inChart) continue
    const half = Math.min(el.box.w, el.box.h) / 2
    const bad = el.s.radius.filter(
      (corner) => corner > 0 && !near(corner, standard.radiiPx) && corner < half - 0.5
    )
    if (bad.length > 0)
      found.push(violation('radius.scale', el, `radius ${[...new Set(bad)].join(', ')}px`))
  }
  return found
}

/** [shadow.scale] Every shadow layer is a focus ring or a layer of one of the four elevation tokens. */
export function shadowScale({ snapshot, standard }: RenderInput): Violation[] {
  const allowed = Object.values(standard.shadows).flat()
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (el.inChart || el.inToaster) continue
    const bad = paintedLayers(el.s.shadow).filter(
      (layer) =>
        !isRing(layer) &&
        !allowed.some(
          ([x, y, blur, spread]) =>
            layer.x === x && layer.y === y && layer.blur === blur && layer.spread === spread
        )
    )
    if (bad.length > 0) {
      found.push(
        violation(
          'shadow.scale',
          el,
          bad.map((l) => `${l.x} ${l.y} ${l.blur} ${l.spread}`).join('; ')
        )
      )
    }
  }
  return found
}

/** [layer.scale] Every z-index is on the layer scale; the toast library keeps its own. */
export function layerScale({ snapshot, standard }: RenderInput): Violation[] {
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (el.inToaster || el.s.zIndex === null || el.s.position === 'static') continue
    if (!standard.zIndex.includes(el.s.zIndex))
      found.push(violation('layer.scale', el, `z-index ${el.s.zIndex}`))
  }
  return found
}

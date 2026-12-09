import { describe, expect, it } from 'vitest'
import {
  composite,
  contrastRatio,
  parseColour,
  sameRgb,
  toHex,
  toOklch,
} from '../measure/colour.ts'
import { isTokenColour, palette, paintedLayers, parseShadow } from '../measure/tokens.ts'

const colour = (value: string) => {
  const parsed = parseColour(value)
  if (!parsed) throw new Error(`unparsed ${value}`)
  return parsed
}

describe('parseColour', () => {
  it('reads the forms Chrome computes', () => {
    expect(toHex(colour('rgb(255, 0, 0)'))).toBe('#ff0000')
    expect(toHex(colour('#0f0'))).toBe('#00ff00')
    expect(toHex(colour('oklch(1 0 0)'))).toBe('#ffffff')
    expect(toHex(colour('oklch(0 0 0)'))).toBe('#000000')
    expect(toHex(colour('oklch(0.628 0.2577 29.23)'))).toBe('#ff0000')
    expect(colour('oklab(0.708 0 0 / 0.5)').a).toBe(0.5)
    expect(colour('rgba(0, 0, 0, 0)').a).toBe(0)
    expect(colour('color(srgb 0 0 1)').b).toBe(1)
  })

  it('refuses what it cannot read', () => {
    expect(parseColour('var(--x)')).toBeUndefined()
  })
})

describe('contrast', () => {
  it('matches the WCAG reference ratios', () => {
    expect(contrastRatio(colour('#000'), colour('#fff'))).toBeCloseTo(21, 2)
    expect(contrastRatio(colour('#767676'), colour('#fff'))).toBeCloseTo(4.54, 2)
    expect(contrastRatio(colour('#777777'), colour('#fff'))).toBeCloseTo(4.48, 2)
  })

  it('composites a translucent colour before comparing', () => {
    const half = composite(colour('rgba(0, 0, 0, 0.5)'), colour('#fff'))
    expect(toHex(half)).toBe('#808080')
  })
})

describe('toOklch', () => {
  it('gives the hue a trader reads as gain or loss', () => {
    expect(Math.abs(toOklch(colour('oklch(0.52 0.15 150)')).h - 150)).toBeLessThan(2)
    expect(toOklch(colour('oklch(0.55 0.21 27)')).h).toBeCloseTo(27, 0)
    expect(toOklch(colour('#808080')).c).toBeLessThan(0.001)
  })
})

describe('tokens', () => {
  const tokens = palette(
    { primary: 'oklch(0.205 0 0)', ring: 'oklch(0.708 0 0)', missing: null },
    [1, 0.9, 0.5, 0.2, 0.1, 0.05]
  )

  it('accepts a token and a token at an allowed opacity', () => {
    expect(isTokenColour(colour('oklch(0.205 0 0)'), tokens)).toBe(true)
    expect(isTokenColour(colour('oklab(0.708 0 0 / 0.5)'), tokens)).toBe(true)
    expect(isTokenColour(colour('transparent'), tokens)).toBe(true)
  })

  it('refuses another colour and an opacity off the list', () => {
    expect(isTokenColour(colour('#16a34a'), tokens)).toBe(false)
    expect(isTokenColour(colour('oklab(0.708 0 0 / 0.3)'), tokens)).toBe(false)
  })

  it('compares RGB within two steps', () => {
    expect(sameRgb(colour('rgb(10, 10, 10)'), colour('rgb(12, 10, 10)'))).toBe(true)
    expect(sameRgb(colour('rgb(10, 10, 10)'), colour('rgb(13, 10, 10)'))).toBe(false)
  })
})

describe('parseShadow', () => {
  it('splits layers and keeps commas inside colours', () => {
    const layers = parseShadow(
      'rgba(0, 0, 0, 0.1) 0px 1px 3px 0px, oklab(0.708 0 0 / 0.5) 0px 0px 0px 3px'
    )
    expect(layers).toHaveLength(2)
    expect(layers[0]).toMatchObject({ x: 0, y: 1, blur: 3, spread: 0, inset: false })
    expect(layers[1]).toMatchObject({ x: 0, y: 0, blur: 0, spread: 3 })
  })

  it('drops the transparent zero layers Tailwind composes', () => {
    expect(
      paintedLayers('rgba(0, 0, 0, 0) 0px 0px 0px 0px, rgba(0, 0, 0, 0.05) 0px 1px 2px 0px')
    ).toHaveLength(1)
    expect(paintedLayers('none')).toHaveLength(0)
  })
})

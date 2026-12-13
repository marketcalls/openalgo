import { describe, expect, it } from 'vitest'
import {
  COLOR_NAMES,
  colorName,
  contrastRatio,
  freeColor,
  INK_ON_LIGHT,
  MASCOT_COLORS,
  mascotFill,
  mascotStops,
  mix,
  readableOn,
  storedColor,
  UNOFFERED_COLOR,
} from './palette'

describe('mascot colours', () => {
  it('reads a palette name, a custom hex, and the names bots wore before the palette', () => {
    expect(colorName('teal')).toBe('teal')
    expect(colorName('violet')).toBe('purple')
    expect(colorName('slate')).toBe('silver')
    expect(colorName('chartreuse')).toBeNull()
    expect(storedColor('#AABBCC')).toBe('#aabbcc')
    expect(storedColor('amber')).toBe('orange')
    expect(storedColor('#abc')).toBeNull()
  })

  it('draws an unknown colour in silver, and a custom one as given', () => {
    expect(mascotFill('chartreuse')).toBe(MASCOT_COLORS.silver)
    expect(mascotFill(null)).toBe(MASCOT_COLORS.silver)
    expect(mascotFill('#12AB34')).toBe('#12ab34')
  })

  it('shades a body from light to dark around its colour', () => {
    const [light, middle, dark] = mascotStops('blue')
    expect(middle).toBe(MASCOT_COLORS.blue)
    expect(light).toBe(mix(MASCOT_COLORS.blue, '#ffffff', 0.55))
    expect(dark).toBe(mix(MASCOT_COLORS.blue, '#000000', 0.42))
    expect(mix('#000000', '#ffffff', 0.5)).toBe('#808080')
  })

  it('shades steel with its own polished stops', () => {
    expect(mascotStops(UNOFFERED_COLOR)).toEqual(['#f1f4f7', '#aeb8c3', '#66717e'])
  })

  it('gives a new bot the first colour no other bot wears, never the built-in one', () => {
    expect(freeColor([])).toBe('green')
    expect(freeColor(['green', 'amber', null])).toBe('blue')
    const everyColour = Object.keys(MASCOT_COLORS).filter((name) => name !== UNOFFERED_COLOR)
    expect(freeColor([...everyColour, 'green', 'blue'])).toBe('red')
    expect(freeColor(everyColour)).not.toBe(UNOFFERED_COLOR)
  })
})

describe('marks drawn on a bot colour', () => {
  it.each(COLOR_NAMES)('stay readable on %s', (name) => {
    const ink = readableOn(name)

    expect(contrastRatio(mascotFill(name), ink)).toBeGreaterThanOrEqual(3)
  })

  it('turn dark on light colours and stay white on dark ones', () => {
    expect(readableOn('yellow')).toBe(INK_ON_LIGHT)
    expect(readableOn('steel')).toBe(INK_ON_LIGHT)
    expect(readableOn('#1e3a8a')).toBe('#ffffff')
  })

  it('measure contrast the WCAG way', () => {
    expect(contrastRatio('#ffffff', '#000000')).toBeCloseTo(21, 5)
    expect(contrastRatio('#777777', '#777777')).toBe(1)
  })
})

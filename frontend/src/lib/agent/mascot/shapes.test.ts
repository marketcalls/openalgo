import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { faceFits, faceOutline } from './faceFit'
import { BODY_SHAPE_IDS, BODY_SHAPES, bodyShapeOf, DEFAULT_BODY_SHAPE } from './shapes'

const SERVER = readFileSync(join(__dirname, '../../../../../services/agent/bots.py'), 'utf8')

describe('body shapes', () => {
  const face = faceOutline()

  it.each(BODY_SHAPE_IDS)('%s holds every face at every glance, with room to spare', (id) => {
    const shape = BODY_SHAPES[id]
    expect(shape.face.scale).toBeGreaterThanOrEqual(1)
    expect(faceFits(shape.outlines, shape.face, face, 4)).toBe(true)
  })

  it.each(BODY_SHAPE_IDS)('%s stays inside the view at rest', (id) => {
    for (const outline of BODY_SHAPES[id].outlines) {
      for (const [x, y] of outline) {
        expect(x).toBeGreaterThanOrEqual(10)
        expect(x).toBeLessThanOrEqual(230)
        expect(y).toBeGreaterThanOrEqual(10)
        expect(y).toBeLessThanOrEqual(230)
      }
    }
  })

  it('offers the same bodies, in the same order, as the server accepts', () => {
    const tuple = SERVER.match(/^BODY_SHAPES = \(([^)]*)\)/m)?.[1] ?? ''
    expect([...tuple.matchAll(/"([a-z]+)"/g)].map((match) => match[1])).toEqual(BODY_SHAPE_IDS)
  })

  it('starts on the candle and falls back to it for anything unknown', () => {
    expect(BODY_SHAPE_IDS[0]).toBe(DEFAULT_BODY_SHAPE)
    expect(bodyShapeOf('ghost')).toBe('ghost')
    for (const value of [null, undefined, '', 'triangle', 'toString', 7]) {
      expect(bodyShapeOf(value)).toBe('candle')
    }
  })

  it('draws the candle exactly as before', () => {
    expect(BODY_SHAPES.candle.d).toBe(
      'M108 56L132 56A54 54 0 0 1 186 110L186 138A54 54 0 0 1 132 192L108 192A54 54 0 0 1 54 138L54 110A54 54 0 0 1 108 56Z' +
        'M120 18L120 18A10 10 0 0 1 130 28L130 58A10 10 0 0 1 120 68L120 68A10 10 0 0 1 110 58L110 28A10 10 0 0 1 120 18Z' +
        'M120 180L120 180A10 10 0 0 1 130 190L130 214A10 10 0 0 1 120 224L120 224A10 10 0 0 1 110 214L110 190A10 10 0 0 1 120 180Z'
    )
  })
})

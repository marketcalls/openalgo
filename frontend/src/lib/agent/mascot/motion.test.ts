import { describe, expect, it } from 'vitest'
import { eyePath, FACES, mixFace, mouthPath } from './face'
import {
  BEATS,
  BLINK_MS,
  blinkAt,
  bodyPose,
  REST,
  STATES,
  seedOf,
  springStep,
  trackAt,
} from './motion'

const SEED = { phase: 0, variant: 0 }

describe('mascot faces', () => {
  it('draws an upright eye as a vertical stroke and a smile dipping below its corners', () => {
    expect(eyePath({ x: 100, y: 115, w: 17, h: 18, tilt: 0, bend: 0 })).toBe(
      'M100 106Q100 115 100 124'
    )
    expect(mouthPath({ x: 120, y: 150, w: 12, depth: 4, tilt: 0 })).toBe('M108 150Q120 158 132 150')
    expect(mouthPath({ x: 120, y: 150, w: 12, depth: -4, tilt: 0 })).toBe(
      'M108 150Q120 142 132 150'
    )
  })

  it('morphs one face into another by mixing every number', () => {
    const halfway = mixFace(FACES.calm, FACES.wide, 0.5)
    expect(halfway.left.h).toBeCloseTo((FACES.calm.left.h + FACES.wide.left.h) / 2)
    expect(mixFace(FACES.calm, FACES.wide, 1)).toEqual(FACES.wide)
  })

  it('names only faces that exist, in every state and beat', () => {
    for (const spec of Object.values(STATES)) {
      for (const face of spec.faces) expect(FACES[face]).toBeDefined()
      expect(spec.faceEvery[0]).toBeLessThanOrEqual(spec.faceEvery[1])
    }
    for (const beat of Object.values(BEATS)) expect(STATES[beat.state]).toBeDefined()
  })
})

describe('mascot motion', () => {
  it('blinks shut and opens again within a blink', () => {
    expect(blinkAt(0)).toBe(1)
    expect(blinkAt(100)).toBeCloseTo(0.06)
    expect(blinkAt(BLINK_MS)).toBe(1)
    expect(blinkAt(Number.POSITIVE_INFINITY)).toBe(1)
  })

  it('settles a spring on its target', () => {
    let value = 0
    let speed = 0
    for (let step = 0; step < 120; step++) [value, speed] = springStep(value, speed, 1, 14, 1 / 60)
    expect(value).toBeCloseTo(1, 3)
  })

  it('loops each track from rest back to rest, inside one unit', () => {
    for (let track = 0; track < 3; track++) {
      expect(trackAt(track, 0)).toBe(0)
      expect(trackAt(track, 0.9999)).toBeCloseTo(0, 2)
      for (let phase = 0; phase < 1; phase += 0.05) {
        expect(Math.abs(trackAt(track, phase))).toBeLessThanOrEqual(1)
      }
    }
  })

  it('starts mascots at different points of their loops', () => {
    expect(seedOf('a')).toEqual(seedOf('a'))
    const phases = new Set(['a', 'b', 'c', 'd'].map((key) => seedOf(key).phase))
    expect(phases.size).toBeGreaterThan(1)
  })

  it('rests with no motion and leans by a held tilt', () => {
    expect(bodyPose({}, SEED, 1234, 0)).toEqual(REST)
    expect(bodyPose({ tilt: 3 }, SEED, 1234, 0).rotate).toBe(3)
  })

  it('grows in from small when a state enters', () => {
    const motion = { enter: [0.05, 800] as const }
    expect(bodyPose(motion, SEED, 0, 0).scale).toBeCloseTo(0.05)
    expect(bodyPose(motion, SEED, 800, 0).scale).toBeCloseTo(1)
  })

  it('squashes only on the way down', () => {
    const motion = { bob: [5, 1000] as const, squash: 0.3 }
    for (let now = 0; now < 1000; now += 25) {
      const pose = bodyPose(motion, SEED, now, 0)
      if (pose.y <= 0) expect(pose.sy).toBe(1)
      else expect(pose.sy).toBeLessThan(1)
    }
  })
})

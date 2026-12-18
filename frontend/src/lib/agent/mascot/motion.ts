import { VIEW_SPAN } from './body'
import type { FaceName } from './face'

/** What a mascot is doing; each has its own body motion, faces and blink rate. */
export type MascotState =
  | 'idle'
  | 'sleeping'
  | 'waking'
  | 'listening'
  | 'thinking'
  | 'searching'
  | 'working'
  | 'happy'
  | 'celebrate'
  | 'surprised'
  | 'sad'
  | 'alerting'
  | 'notifying'
  | 'spawning'
  | 'proud'
  | 'curious'

/** Amplitude, then period in ms. */
type Loop = readonly [number, number]
type Range = readonly [number, number]

export interface Motion {
  /** Up and down, in body units; squashes against the ground on the way down. */
  bob?: Loop
  /** Rocking, in degrees. */
  sway?: Loop
  /** Breathing, as a fraction of size. */
  pulse?: Loop
  /** The face looking side to side, in face units. */
  glance?: Loop
  /** Shaking, in body units. */
  jitter?: Loop
  squash?: number
  /** A held lean, in degrees. */
  tilt?: number
  /** Grows from this scale over the given ms when the state starts. */
  enter?: Loop
}

export interface StateSpec {
  motion: Motion
  /** The first is the face the state starts on and rests on. */
  faces: readonly [FaceName, ...FaceName[]]
  faceEvery: Range
  /** Null for a state whose eyes stay as drawn. */
  blinkEvery: Range | null
  effect?: 'confetti' | 'bang'
  /** Animates wherever it shows, not only while hovered. */
  active: boolean
}

export const STATES: Record<MascotState, StateSpec> = {
  idle: {
    motion: { pulse: [0.02, 3800], glance: [5, 4200] },
    faces: ['calm', 'smile', 'listen'],
    faceEvery: [9000, 16000],
    blinkEvery: [5000, 12000],
    active: false,
  },
  sleeping: {
    motion: { pulse: [0.03, 4800], tilt: 3 },
    faces: ['sleepy'],
    faceEvery: [8000, 12000],
    blinkEvery: null,
    active: false,
  },
  waking: {
    motion: { enter: [0.9, 650], pulse: [0.03, 2200] },
    faces: ['wide', 'calm'],
    faceEvery: [800, 800],
    blinkEvery: null,
    active: true,
  },
  listening: {
    motion: { bob: [2, 2600], pulse: [0.012, 2600] },
    faces: ['listen', 'smile', 'calm'],
    faceEvery: [3000, 5500],
    blinkEvery: [3000, 7000],
    active: true,
  },
  thinking: {
    motion: { sway: [1.8, 3000], pulse: [0.01, 3000], glance: [4, 3000] },
    faces: ['ponder', 'curious', 'calm', 'scan'],
    faceEvery: [2000, 3600],
    blinkEvery: [3500, 7000],
    active: true,
  },
  searching: {
    motion: { bob: [3, 1400], sway: [2.2, 1400] },
    faces: ['scan', 'ponder', 'curious'],
    faceEvery: [1000, 1800],
    blinkEvery: [1600, 4000],
    active: true,
  },
  working: {
    motion: { bob: [2.5, 900], squash: 0.16 },
    faces: ['focus', 'calm', 'ponder'],
    faceEvery: [1800, 3200],
    blinkEvery: [2800, 5500],
    active: true,
  },
  happy: {
    motion: { bob: [5, 820], squash: 0.2 },
    faces: ['glad', 'smile'],
    faceEvery: [2500, 4500],
    blinkEvery: [2500, 5000],
    active: false,
  },
  celebrate: {
    motion: { bob: [9, 480], sway: [4, 960], squash: 0.24 },
    faces: ['glad', 'proud', 'smile'],
    faceEvery: [1400, 2600],
    blinkEvery: [2200, 4500],
    effect: 'confetti',
    active: true,
  },
  surprised: {
    motion: { enter: [1.14, 340], jitter: [0.8, 120] },
    faces: ['wide'],
    faceEvery: [2500, 4000],
    blinkEvery: [1800, 3500],
    active: true,
  },
  sad: {
    motion: { pulse: [0.02, 4600], tilt: 3 },
    faces: ['down'],
    faceEvery: [4000, 7000],
    blinkEvery: [4000, 8000],
    active: false,
  },
  alerting: {
    motion: { jitter: [2.4, 85] },
    faces: ['wide', 'down'],
    faceEvery: [2000, 3600],
    blinkEvery: null,
    effect: 'bang',
    active: true,
  },
  notifying: {
    motion: { bob: [4, 700], sway: [2.5, 700] },
    faces: ['wide', 'smile'],
    faceEvery: [1500, 2600],
    blinkEvery: [2000, 4000],
    active: true,
  },
  spawning: {
    motion: { enter: [0.05, 820], pulse: [0.014, 3600] },
    faces: ['wide', 'calm'],
    faceEvery: [1200, 1200],
    blinkEvery: null,
    active: true,
  },
  proud: {
    motion: { bob: [1.6, 2400], pulse: [0.02, 2400] },
    faces: ['proud', 'smile'],
    faceEvery: [3500, 6000],
    blinkEvery: [3500, 7000],
    active: false,
  },
  curious: {
    motion: { sway: [3.4, 1900], tilt: -4, glance: [5, 1900] },
    faces: ['curious', 'listen', 'ponder'],
    faceEvery: [1800, 3200],
    blinkEvery: [2500, 5500],
    active: false,
  },
}

/** A one-off reaction to something that just happened. */
export type MascotBeat =
  | 'arrive'
  | 'switch'
  | 'customize'
  | 'alert'
  | 'working'
  | 'success'
  | 'failure'
  | 'celebrate'

export interface BeatSpec {
  state: MascotState
  /** A full turn of the face, over this many ms. */
  spin?: number
  blink?: boolean
}

export const BEATS: Record<MascotBeat, BeatSpec> = {
  arrive: { state: 'spawning', spin: 900 },
  switch: { state: 'waking', spin: 620 },
  customize: { state: 'proud', blink: true },
  alert: { state: 'alerting' },
  working: { state: 'working' },
  success: { state: 'happy', blink: true },
  failure: { state: 'sad' },
  celebrate: { state: 'celebrate', spin: 700 },
}

export const BEAT_MS = 1400

/** A beat to play; a new `nonce` plays it again. */
export interface MascotBeatCue {
  kind: MascotBeat
  nonce: number
}

export const BLINK_MS = 260
const BLINK_CLOSE_MS = 90
const BLINK_HOLD_MS = 33
const BLINK_SHUT = 0.06

/** The eyes' height, as a fraction, `elapsed` ms into a blink. */
export function blinkAt(elapsed: number): number {
  if (elapsed <= 0 || elapsed >= BLINK_MS) return 1
  if (elapsed < BLINK_CLOSE_MS) {
    const t = elapsed / BLINK_CLOSE_MS
    return 1 - (1 - BLINK_SHUT) * t * t * (3 - 2 * t)
  }
  if (elapsed < BLINK_CLOSE_MS + BLINK_HOLD_MS) return BLINK_SHUT
  const t = (elapsed - BLINK_CLOSE_MS - BLINK_HOLD_MS) / (BLINK_MS - BLINK_CLOSE_MS - BLINK_HOLD_MS)
  return BLINK_SHUT + (1 - BLINK_SHUT) * overshoot(t)
}

function overshoot(t: number): number {
  const back = 1.4
  const u = t - 1
  return 1 + (back + 1) * u * u * u + back * u * u
}

/** One step of a critically damped spring towards `target`. */
export function springStep(
  value: number,
  velocity: number,
  target: number,
  omega: number,
  seconds: number
): [number, number] {
  const step = Math.min(seconds, 0.05)
  const next = velocity + (-2 * omega * velocity - omega * omega * (value - target)) * step
  return [value + next * step, next]
}

export function between([low, high]: Range, random: () => number = Math.random): number {
  return low + (high - low) * random()
}

/** Keys of a smooth loop, `[phase, value]`, from 0 back round to 0. */
const TRACKS: readonly (readonly (readonly [number, number])[])[] = [
  [
    [0, 0],
    [0.25, 1],
    [0.4, 0.9],
    [0.7, -1],
    [0.82, -0.9],
    [1, 0],
  ],
  [
    [0, 0],
    [0.18, 0.7],
    [0.3, 0.75],
    [0.5, -0.5],
    [0.6, -0.45],
    [0.78, 0.5],
    [0.88, 0.45],
    [1, 0],
  ],
  [
    [0, 0],
    [0.32, 1],
    [0.45, 0.95],
    [0.6, 0.15],
    [0.7, 0.2],
    [0.86, -1],
    [1, 0],
  ],
]

export function trackAt(track: number, phase: number): number {
  const keys = TRACKS[((track % TRACKS.length) + TRACKS.length) % TRACKS.length]
  const at = phase - Math.floor(phase)
  for (let index = 1; index < keys.length; index++) {
    const [endAt, endValue] = keys[index]
    if (at <= endAt) {
      const [startAt, startValue] = keys[index - 1]
      const t = (at - startAt) / (endAt - startAt)
      return startValue + (endValue - startValue) * t * t * (3 - 2 * t)
    }
  }
  return 0
}

/** Where each mascot starts in its loops, so a list of them never moves in step. */
export interface Seed {
  phase: number
  variant: number
}

export function seedOf(key: string): Seed {
  let hash = 0x811c9dc5
  for (let index = 0; index < key.length; index++) {
    hash ^= key.charCodeAt(index)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return { phase: (hash % 1000) / 1000, variant: (hash >>> 10) % 3 }
}

export interface Pose {
  x: number
  y: number
  rotate: number
  scale: number
  sx: number
  sy: number
  /** How far the face has slid sideways, in face units. */
  look: number
}

export const REST: Pose = { x: 0, y: 0, rotate: 0, scale: 1, sx: 1, sy: 1, look: 0 }

const LANE_SHIFT = 0.37

function lane(seed: Seed, index: number, now: number, period: number): number {
  return trackAt(seed.variant + index, now / period + seed.phase + index * LANE_SHIFT)
}

/** The body's pose `now` ms into a state that started at `since`. */
export function bodyPose(motion: Motion, seed: Seed, now: number, since: number): Pose {
  const pose: Pose = { ...REST, rotate: motion.tilt ?? 0 }
  if (motion.bob) {
    const value = lane(seed, 0, now, motion.bob[1])
    pose.y -= motion.bob[0] * value
    if (motion.squash && value < 0) {
      pose.sy = 1 - 0.5 * motion.squash * -value
      pose.sx = 1 + 0.5 * motion.squash * -value
    }
  }
  if (motion.sway) pose.rotate += motion.sway[0] * lane(seed, 1, now, motion.sway[1])
  if (motion.glance) pose.look = motion.glance[0] * lane(seed, 1, now, motion.glance[1])
  if (motion.pulse) pose.scale += motion.pulse[0] * lane(seed, 2, now, motion.pulse[1])
  if (motion.jitter) {
    const [amplitude, period] = motion.jitter
    const turn = (2 * Math.PI * (now + seed.phase * period)) / period
    pose.x += amplitude * Math.sin(turn)
    pose.y += amplitude * Math.sin(turn / 0.63 + 1.1)
  }
  if (motion.enter) {
    const [from, ms] = motion.enter
    const t = Math.min(1, Math.max(0, (now - since) / ms))
    pose.scale *= from + (1 - from) * easeOutBack(t)
  }
  return pose
}

function easeOutBack(t: number): number {
  const back = 1.7
  const u = t - 1
  return 1 + (back + 1) * u * u * u + back * u * u
}

export function mixPose(a: Pose, b: Pose, t: number): Pose {
  return {
    x: a.x + (b.x - a.x) * t,
    y: a.y + (b.y - a.y) * t,
    rotate: a.rotate + (b.rotate - a.rotate) * t,
    scale: a.scale + (b.scale - a.scale) * t,
    sx: a.sx + (b.sx - a.sx) * t,
    sy: a.sy + (b.sy - a.sy) * t,
    look: a.look + (b.look - a.look) * t,
  }
}

/** True when the motion moves fast enough to need every frame rather than every other. */
export function isBrisk(motion: Motion, size: number): boolean {
  const perUnit = size / VIEW_SPAN
  const frame = 33
  const speeds = [
    motion.bob ? (Math.PI * motion.bob[0] * perUnit * frame) / motion.bob[1] : 0,
    motion.jitter ? (2 * Math.PI * motion.jitter[0] * perUnit * frame) / motion.jitter[1] : 0,
    motion.sway ? (Math.PI * motion.sway[0] * (size / 360) * frame) / motion.sway[1] : 0,
  ]
  return Math.max(...speeds) > 0.5
}

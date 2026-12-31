/**
 * The mascot's face, in the 240-unit box its body is drawn in. Each eye is one
 * stroke with round caps from end to end through a quadratic bend, so a pill,
 * a dot, a slit and an arc are all the same six numbers, and any face morphs
 * into any other by mixing them.
 */
export interface Eye {
  x: number
  y: number
  /** Stroke width. */
  w: number
  /** Length from cap centre to cap centre; 0 draws a dot. */
  h: number
  /** Degrees from upright; 90 lies the eye flat. */
  tilt: number
  /** How far the middle bows out, across the eye; positive bows up when lying flat. */
  bend: number
}

export interface Mouth {
  x: number
  y: number
  /** Half the width, from the centre to either corner. */
  w: number
  /** How far the middle dips; negative frowns. */
  depth: number
  tilt: number
}

export interface Face {
  left: Eye
  right: Eye
  mouth: Mouth
}

export const FACE_CENTRE = { x: 120, y: 124 } as const

export const MOUTH_STROKE = 8

const LEFT = 100
const RIGHT = 140
const EYES = 115
const MOUTH = 151

function pair(eye: Omit<Eye, 'x'>, spread = 0): Pick<Face, 'left' | 'right'> {
  return {
    left: { ...eye, x: LEFT - spread, tilt: eye.tilt },
    right: { ...eye, x: RIGHT + spread, tilt: 0 - eye.tilt },
  }
}

export const FACES = {
  calm: {
    ...pair({ y: EYES, w: 17, h: 18, tilt: 0, bend: 0 }),
    mouth: { x: 120, y: MOUTH, w: 12, depth: 4, tilt: 0 },
  },
  smile: {
    ...pair({ y: EYES, w: 17, h: 15, tilt: 0, bend: 0 }),
    mouth: { x: 120, y: MOUTH - 1, w: 15, depth: 8, tilt: 0 },
  },
  glad: {
    left: { x: LEFT, y: EYES + 3, w: 12, h: 20, tilt: 90, bend: 7 },
    right: { x: RIGHT, y: EYES + 3, w: 12, h: 20, tilt: 90, bend: 7 },
    mouth: { x: 120, y: MOUTH - 2, w: 17, depth: 11, tilt: 0 },
  },
  curious: {
    left: { x: LEFT, y: EYES - 2, w: 18, h: 22, tilt: 0, bend: 0 },
    right: { x: RIGHT, y: EYES + 3, w: 16, h: 10, tilt: 0, bend: 0 },
    mouth: { x: 122, y: MOUTH, w: 8, depth: 1, tilt: -10 },
  },
  ponder: {
    left: { x: LEFT + 7, y: EYES - 7, w: 16, h: 15, tilt: 0, bend: 0 },
    right: { x: RIGHT + 7, y: EYES - 7, w: 16, h: 15, tilt: 0, bend: 0 },
    mouth: { x: 125, y: MOUTH, w: 9, depth: 0, tilt: 9 },
  },
  focus: {
    ...pair({ y: EYES + 5, w: 17, h: 8, tilt: 0, bend: 0 }),
    mouth: { x: 120, y: MOUTH + 1, w: 9, depth: 1, tilt: 0 },
  },
  scan: {
    left: { x: LEFT - 8, y: EYES, w: 17, h: 16, tilt: 0, bend: 0 },
    right: { x: RIGHT - 8, y: EYES, w: 17, h: 16, tilt: 0, bend: 0 },
    mouth: { x: 115, y: MOUTH, w: 8, depth: 2, tilt: 0 },
  },
  wide: {
    ...pair({ y: EYES - 1, w: 23, h: 5, tilt: 0, bend: 0 }, 1),
    mouth: { x: 120, y: MOUTH + 1, w: 6, depth: 0, tilt: 0 },
  },
  sleepy: {
    left: { x: LEFT, y: EYES + 5, w: 7, h: 18, tilt: 90, bend: -4 },
    right: { x: RIGHT, y: EYES + 5, w: 7, h: 18, tilt: 90, bend: -4 },
    mouth: { x: 120, y: MOUTH, w: 8, depth: 2, tilt: 0 },
  },
  down: {
    ...pair({ y: EYES + 2, w: 16, h: 13, tilt: 14, bend: 0 }),
    mouth: { x: 120, y: MOUTH + 3, w: 12, depth: -6, tilt: 0 },
  },
  proud: {
    left: { x: LEFT, y: EYES + 2, w: 12, h: 18, tilt: 90, bend: 4 },
    right: { x: RIGHT, y: EYES + 2, w: 12, h: 18, tilt: 90, bend: 4 },
    mouth: { x: 121, y: MOUTH - 1, w: 14, depth: 7, tilt: -6 },
  },
  listen: {
    ...pair({ y: EYES + 4, w: 17, h: 20, tilt: 0, bend: 0 }),
    mouth: { x: 120, y: MOUTH + 2, w: 10, depth: 5, tilt: 0 },
  },
} as const satisfies Record<string, Face>

export type FaceName = keyof typeof FACES

function between(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

function mixEye(a: Eye, b: Eye, t: number): Eye {
  return {
    x: between(a.x, b.x, t),
    y: between(a.y, b.y, t),
    w: between(a.w, b.w, t),
    h: between(a.h, b.h, t),
    tilt: between(a.tilt, b.tilt, t),
    bend: between(a.bend, b.bend, t),
  }
}

export function mixFace(a: Face, b: Face, t: number): Face {
  return {
    left: mixEye(a.left, b.left, t),
    right: mixEye(a.right, b.right, t),
    mouth: {
      x: between(a.mouth.x, b.mouth.x, t),
      y: between(a.mouth.y, b.mouth.y, t),
      w: between(a.mouth.w, b.mouth.w, t),
      depth: between(a.mouth.depth, b.mouth.depth, t),
      tilt: between(a.mouth.tilt, b.mouth.tilt, t),
    },
  }
}

function round(value: number): number {
  return Math.round(value * 100) / 100
}

function stroke(x: number, y: number, half: number, bow: number, degrees: number): string {
  const angle = (degrees * Math.PI) / 180
  const along = { x: Math.sin(angle), y: Math.cos(angle) }
  const across = { x: Math.cos(angle), y: -Math.sin(angle) }
  const start = `${round(x - along.x * half)} ${round(y - along.y * half)}`
  const bendAt = `${round(x + across.x * bow * 2)} ${round(y + across.y * bow * 2)}`
  const end = `${round(x + along.x * half)} ${round(y + along.y * half)}`
  return `M${start}Q${bendAt} ${end}`
}

export function eyePath(eye: Eye): string {
  return stroke(eye.x, eye.y, eye.h / 2, eye.bend, eye.tilt)
}

export function mouthPath(mouth: Mouth): string {
  return stroke(mouth.x, mouth.y, mouth.w, -mouth.depth, mouth.tilt + 90)
}

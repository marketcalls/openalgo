/**
 * The bodies a bot's mascot can wear, drawn in the same 240-unit box as the
 * face. Each is one or more closed outlines, all wound clockwise so overlapping
 * outlines fill as one. A body carries the path it is drawn with and the same
 * outline as points, which the tests use to prove every face fits.
 */

export type Point = readonly [number, number]

/** Where the face sits on a body: its centre, and its size against the candle's face. */
export interface FaceAnchor {
  x: number
  y: number
  scale: number
}

export interface BodyShape {
  name: string
  d: string
  outlines: readonly (readonly Point[])[]
  face: FaceAnchor
}

const CURVE_STEPS = 16

function fixed(value: number): string {
  return (Math.round(value * 10) / 10).toString()
}

function at(point: Point): string {
  return `${fixed(point[0])} ${fixed(point[1])}`
}

class Pen {
  private d = ''
  private outline: Point[] = []
  readonly outlines: Point[][] = []
  private here: Point = [0, 0]

  move(point: Point): this {
    this.d += `M${at(point)}`
    this.outline = [point]
    this.outlines.push(this.outline)
    this.here = point
    return this
  }

  line(point: Point): this {
    this.d += `L${at(point)}`
    this.outline.push(point)
    this.here = point
    return this
  }

  /** A circular arc around `centre`, clockwise on screen from `from` to `to` degrees. */
  arc(centre: Point, radius: number, from: number, to: number): this {
    const pieces = Math.max(1, Math.ceil(Math.abs(to - from) / 90))
    const sweep = to > from ? 1 : 0
    for (let piece = 1; piece <= pieces; piece++) {
      const end = pointOn(centre, radius, from + ((to - from) * piece) / pieces)
      this.d += `A${fixed(radius)} ${fixed(radius)} 0 0 ${sweep} ${at(end)}`
    }
    for (let step = 1; step <= CURVE_STEPS; step++) {
      this.outline.push(pointOn(centre, radius, from + ((to - from) * step) / CURVE_STEPS))
    }
    this.here = pointOn(centre, radius, to)
    return this
  }

  cubic(first: Point, second: Point, end: Point): this {
    this.d += `C${at(first)} ${at(second)} ${at(end)}`
    const start = this.here
    for (let step = 1; step <= CURVE_STEPS; step++) {
      const t = step / CURVE_STEPS
      const u = 1 - t
      this.outline.push([
        u * u * u * start[0] +
          3 * u * u * t * first[0] +
          3 * u * t * t * second[0] +
          t * t * t * end[0],
        u * u * u * start[1] +
          3 * u * u * t * first[1] +
          3 * u * t * t * second[1] +
          t * t * t * end[1],
      ])
    }
    this.here = end
    return this
  }

  close(): this {
    this.d += 'Z'
    return this
  }

  path(): string {
    return this.d
  }
}

function pointOn(centre: Point, radius: number, degrees: number): Point {
  const angle = (degrees * Math.PI) / 180
  return [centre[0] + radius * Math.cos(angle), centre[1] + radius * Math.sin(angle)]
}

function roundedRect(pen: Pen, x: number, y: number, width: number, height: number, r: number) {
  pen
    .move([x + r, y])
    .line([x + width - r, y])
    .arc([x + width - r, y + r], r, -90, 0)
    .line([x + width, y + height - r])
    .arc([x + width - r, y + height - r], r, 0, 90)
    .line([x + r, y + height])
    .arc([x + r, y + height - r], r, 90, 180)
    .line([x, y + r])
    .arc([x + r, y + r], r, 180, 270)
    .close()
}

function circle(pen: Pen, centre: Point, r: number) {
  pen
    .move([centre[0] + r, centre[1]])
    .arc(centre, r, 0, 360)
    .close()
}

/** A closed curve through `points`, smoothed so it passes through each one. */
function smooth(pen: Pen, points: readonly Point[]) {
  const count = points.length
  const point = (index: number) => points[(index + count) % count]
  pen.move(points[0])
  for (let index = 0; index < count; index++) {
    const [before, from, to, after] = [
      point(index - 1),
      point(index),
      point(index + 1),
      point(index + 2),
    ]
    pen.cubic(
      [from[0] + (to[0] - before[0]) / 6, from[1] + (to[1] - before[1]) / 6],
      [to[0] - (after[0] - from[0]) / 6, to[1] - (after[1] - from[1]) / 6],
      to
    )
  }
  pen.close()
}

/** A polygon whose corners are filleted, each with its own radius; concave corners too. */
function roundedPolygon(pen: Pen, corners: readonly Point[], radii: readonly number[]) {
  const count = corners.length
  corners.forEach((corner, index) => {
    const before = corners[(index + count - 1) % count]
    const after = corners[(index + 1) % count]
    const r = radii[index % radii.length]
    const toBefore = unit([before[0] - corner[0], before[1] - corner[1]])
    const toAfter = unit([after[0] - corner[0], after[1] - corner[1]])
    const half = Math.acos(toBefore[0] * toAfter[0] + toBefore[1] * toAfter[1]) / 2
    const reach = r / Math.tan(half)
    const enter: Point = [corner[0] + toBefore[0] * reach, corner[1] + toBefore[1] * reach]
    const leave: Point = [corner[0] + toAfter[0] * reach, corner[1] + toAfter[1] * reach]
    const bisector = unit([toBefore[0] + toAfter[0], toBefore[1] + toAfter[1]])
    const centre: Point = [
      corner[0] + (bisector[0] * r) / Math.sin(half),
      corner[1] + (bisector[1] * r) / Math.sin(half),
    ]
    const from = degreesOf(enter, centre)
    let to = degreesOf(leave, centre)
    const turnsRight =
      (corner[0] - before[0]) * (after[1] - corner[1]) -
        (corner[1] - before[1]) * (after[0] - corner[0]) >
      0
    if (turnsRight && to < from) to += 360
    if (!turnsRight && to > from) to -= 360
    if (index === 0) pen.move(enter)
    else pen.line(enter)
    pen.arc(centre, r, from, to)
  })
  pen.close()
}

function unit(vector: Point): Point {
  const length = Math.hypot(vector[0], vector[1])
  return [vector[0] / length, vector[1] / length]
}

function degreesOf(point: Point, centre: Point): number {
  return (Math.atan2(point[1] - centre[1], point[0] - centre[0]) * 180) / Math.PI
}

function around(
  count: number,
  radius: (index: number) => number,
  centre: Point,
  start = -90
): Point[] {
  return Array.from({ length: count }, (_, index) =>
    pointOn(centre, radius(index), start + (360 * index) / count)
  )
}

function sampled(count: number, at: (t: number) => Point): Point[] {
  return Array.from({ length: count }, (_, index) => at((2 * Math.PI * index) / count))
}

function body(name: string, face: FaceAnchor, draw: (pen: Pen) => void): BodyShape {
  const pen = new Pen()
  draw(pen)
  return { name, d: pen.path(), outlines: pen.outlines, face }
}

/** Every body, in the order the picker shows them; the candle is the one a bot starts in. */
export const BODY_SHAPES = {
  candle: body('Candle', { x: 120, y: 124, scale: 1 }, (pen) => {
    roundedRect(pen, 54, 56, 132, 136, 54)
    roundedRect(pen, 110, 18, 20, 50, 10)
    roundedRect(pen, 110, 180, 20, 44, 10)
  }),
  circle: body('Circle', { x: 120, y: 126, scale: 1.1 }, (pen) => circle(pen, [120, 122], 84)),
  squircle: body('Squircle', { x: 120, y: 126, scale: 1.1 }, (pen) =>
    smooth(
      pen,
      sampled(32, (t) => {
        const [c, s] = [Math.cos(t), Math.sin(t)]
        return [
          120 + 82 * Math.sign(c) * Math.abs(c) ** 0.5,
          122 + 82 * Math.sign(s) * Math.abs(s) ** 0.5,
        ]
      })
    )
  ),
  capsule: body('Capsule', { x: 120, y: 128, scale: 1.1 }, (pen) =>
    roundedRect(pen, 52, 28, 136, 190, 68)
  ),
  blob: body('Blob', { x: 120, y: 128, scale: 1.1 }, (pen) =>
    smooth(
      pen,
      sampled(20, (t) => {
        const r =
          84 *
          (1 +
            0.07 * Math.sin(2 * t + 0.6) +
            0.05 * Math.sin(3 * t + 2.1) +
            0.03 * Math.sin(5 * t + 0.9))
        return [120 + r * Math.cos(t), 124 + r * Math.sin(t)]
      })
    )
  ),
  egg: body('Egg', { x: 120, y: 134, scale: 1.1 }, (pen) =>
    smooth(
      pen,
      sampled(24, (t) => [
        120 + 76 * Math.cos(t) * (1 + 0.14 * Math.sin(t)),
        124 + 94 * Math.sin(t),
      ])
    )
  ),
  drop: body('Drop', { x: 120, y: 144, scale: 1.1 }, (pen) =>
    pen
      .move([120, 16])
      .cubic([142, 46], [194, 94], [194, 142])
      .arc([120, 142], 74, 0, 180)
      .cubic([46, 94], [98, 46], [120, 16])
      .close()
  ),
  cloud: body('Cloud', { x: 120, y: 138, scale: 1.1 }, (pen) => {
    roundedRect(pen, 36, 112, 170, 94, 46)
    circle(pen, [82, 124], 44)
    circle(pen, [132, 98], 58)
    circle(pen, [176, 136], 40)
  }),
  ghost: body('Ghost', { x: 120, y: 128, scale: 1.1 }, (pen) => {
    pen.move([38, 122]).arc([120, 122], 82, 180, 360).line([202, 202])
    for (let index = 0; index < 4; index++) {
      const from = 202 - index * 41
      pen.cubic([from - 4, 226], [from - 37, 226], [from - 41, 202])
    }
    pen.close()
  }),
  shield: body('Shield', { x: 120, y: 118, scale: 1.1 }, (pen) =>
    pen
      .move([66, 30])
      .line([174, 30])
      .arc([174, 50], 20, -90, 0)
      .line([194, 110])
      .cubic([194, 162], [160, 198], [120, 218])
      .cubic([80, 198], [46, 162], [46, 110])
      .line([46, 50])
      .arc([66, 50], 20, 180, 270)
      .close()
  ),
  hexagon: body('Hexagon', { x: 120, y: 126, scale: 1.1 }, (pen) =>
    roundedPolygon(
      pen,
      around(6, () => 98, [120, 122]),
      [20]
    )
  ),
  diamond: body('Diamond', { x: 120, y: 128, scale: 1.1 }, (pen) =>
    roundedPolygon(
      pen,
      around(4, () => 104, [120, 122]),
      [24]
    )
  ),
  star: body('Star', { x: 120, y: 134, scale: 1.1 }, (pen) =>
    roundedPolygon(
      pen,
      around(10, (index) => (index % 2 === 0 ? 106 : 62), [120, 132]),
      [14, 10]
    )
  ),
} as const satisfies Record<string, BodyShape>

export type BodyShapeId = keyof typeof BODY_SHAPES

export const BODY_SHAPE_IDS = Object.keys(BODY_SHAPES) as BodyShapeId[]

export const DEFAULT_BODY_SHAPE: BodyShapeId = 'candle'

/** The body a stored or streamed value names, or the candle for anything unknown. */
export function bodyShapeOf(value: unknown): BodyShapeId {
  return typeof value === 'string' && Object.hasOwn(BODY_SHAPES, value)
    ? (value as BodyShapeId)
    : DEFAULT_BODY_SHAPE
}

/** Moves the face from its own box onto a body, at the body's anchor. */
export function faceTransform(anchor: FaceAnchor, centre: Point): string {
  return (
    `translate(${anchor.x} ${anchor.y}) scale(${anchor.scale}) ` +
    `translate(${-centre[0]} ${-centre[1]})`
  )
}

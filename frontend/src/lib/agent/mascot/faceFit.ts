import { eyePath, FACE_CENTRE, FACES, MOUTH_STROKE, mouthPath } from './face'
import type { FaceAnchor, Point } from './shapes'

/** How far the face travels when it looks around: the pointer's reach plus the idle glance. */
const GLANCES: readonly Point[] = [
  [0, 0],
  [17, 0],
  [-17, 0],
  [0, 8],
  [0, -8],
  [13.5, 5.7],
  [-13.5, 5.7],
  [13.5, -5.7],
  [-13.5, -5.7],
]

function strokePoints(path: string, width: number): Point[] {
  const [x0, y0, cx, cy, x1, y1] = (path.match(/-?\d+(\.\d+)?/g) ?? []).map(Number)
  const points: Point[] = []
  for (let step = 0; step <= 10; step++) {
    const t = step / 10
    const u = 1 - t
    const x = u * u * x0 + 2 * u * t * cx + t * t * x1
    const y = u * u * y0 + 2 * u * t * cy + t * t * y1
    for (let k = 0; k < 12; k++) {
      const angle = (k * Math.PI) / 6
      points.push([x + (width / 2) * Math.cos(angle), y + (width / 2) * Math.sin(angle)])
    }
  }
  return points
}

function hull(points: readonly Point[]): Point[] {
  const sorted = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1])
  const cross = (o: Point, a: Point, b: Point) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
  const half = (list: readonly Point[]) => {
    const kept: Point[] = []
    for (const point of list) {
      while (kept.length >= 2 && cross(kept[kept.length - 2], kept[kept.length - 1], point) <= 0) {
        kept.pop()
      }
      kept.push(point)
    }
    kept.pop()
    return kept
  }
  return [...half(sorted), ...half([...sorted].reverse())]
}

/**
 * The outline around everything any face can ink at any glance, in the face's
 * own box, sampled every two units. A body holds the face when it holds this.
 */
export function faceOutline(): Point[] {
  const corners = hull(faceReach())
  const points: Point[] = []
  corners.forEach((from, index) => {
    const to = corners[(index + 1) % corners.length]
    const steps = Math.max(1, Math.ceil(Math.hypot(to[0] - from[0], to[1] - from[1]) / 2))
    for (let step = 0; step < steps; step++) {
      points.push([
        from[0] + ((to[0] - from[0]) * step) / steps,
        from[1] + ((to[1] - from[1]) * step) / steps,
      ])
    }
  })
  return points
}

/** Every point any face can ink, at every glance, in the face's own box. */
export function faceReach(): Point[] {
  const points: Point[] = []
  for (const face of Object.values(FACES)) {
    const inked = [
      ...strokePoints(eyePath(face.left), face.left.w),
      ...strokePoints(eyePath(face.right), face.right.w),
      ...strokePoints(mouthPath(face.mouth), MOUTH_STROKE),
    ]
    for (const [dx, dy] of GLANCES) {
      for (const [x, y] of inked) points.push([x + dx, y + dy])
    }
  }
  return points
}

function contains(outline: readonly Point[], [x, y]: Point): boolean {
  let inside = false
  for (let i = 0, j = outline.length - 1; i < outline.length; j = i++) {
    const [xi, yi] = outline[i]
    const [xj, yj] = outline[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

function distanceToEdge(outline: readonly Point[], [x, y]: Point): number {
  let nearest = Number.POSITIVE_INFINITY
  for (let i = 0, j = outline.length - 1; i < outline.length; j = i++) {
    const [ax, ay] = outline[j]
    const [bx, by] = outline[i]
    const length = (bx - ax) ** 2 + (by - ay) ** 2
    const t =
      length === 0
        ? 0
        : Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length))
    nearest = Math.min(nearest, Math.hypot(x - (ax + t * (bx - ax)), y - (ay + t * (by - ay))))
  }
  return nearest
}

/** True when every point of `reach`, placed by `anchor`, sits at least `margin` inside one outline. */
export function faceFits(
  outlines: readonly (readonly Point[])[],
  anchor: FaceAnchor,
  reach: readonly Point[],
  margin: number
): boolean {
  return reach.every(([x, y]) => {
    const placed: Point = [
      anchor.x + (x - FACE_CENTRE.x) * anchor.scale,
      anchor.y + (y - FACE_CENTRE.y) * anchor.scale,
    ]
    return outlines.some(
      (outline) => contains(outline, placed) && distanceToEdge(outline, placed) >= margin
    )
  })
}

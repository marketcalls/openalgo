/** The mascot's body: a soft candlestick, drawn in a 240-unit box with room around it. */
export const VIEW_BOX = '10 10 220 220'
export const VIEW_SPAN = 220

/** The area the shading and the cut-out cover, wider than the view so motion never clips it. */
export const PAINT = { origin: -30, span: 300 } as const

export const BODY_RECTS = [
  { x: 54, y: 56, width: 132, height: 136, rx: 54 },
  { x: 110, y: 18, width: 20, height: 50, rx: 10 },
  { x: 110, y: 180, width: 20, height: 44, rx: 10 },
] as const

export const CENTRE = { x: 120, y: 124 } as const
export const GROUND = { x: 120, y: 224 } as const

/** The exclamation mark the body turns into while it alerts. */
export const BANG = {
  bar: { x1: 120, y1: 66, x2: 120, y2: 140, width: 30 },
  dot: { cx: 120, cy: 186, r: 18 },
} as const

/** The highlight's centre, top right, where the light falls. */
export const SHINE = { cx: 158, cy: 72, r: 82 } as const

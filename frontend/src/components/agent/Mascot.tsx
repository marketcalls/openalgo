import { useEffect, useId, useRef } from 'react'
import { MascotAnimator, type MascotParts } from '@/lib/agent/mascot/animator'
import { BANG, PAINT, SHINE, VIEW_BOX } from '@/lib/agent/mascot/body'
import { eyePath, FACE_CENTRE, FACES, MOUTH_STROKE, mouthPath } from '@/lib/agent/mascot/face'
import { type MascotBeatCue, type MascotState, STATES, seedOf } from '@/lib/agent/mascot/motion'
import { mascotStops } from '@/lib/agent/mascot/palette'
import { BODY_SHAPES, bodyShapeOf, faceTransform } from '@/lib/agent/mascot/shapes'
import { cn } from '@/lib/utils'

export interface MascotProps {
  /** Width and height in px. */
  size: number
  /** A palette name or `#rrggbb`. */
  color?: string | null
  /** Draws the face in this ink; unset cuts it out of the body. */
  faceColor?: 'white' | 'black' | null
  /** The body's shape; unset or unknown is the candle. */
  shape?: string | null
  state?: MascotState
  /** Overrides whether the state animates; unset animates only the busy states. */
  animated?: boolean
  beat?: MascotBeatCue | null
  /** Names the mascot to assistive tech; without one it is decorative. */
  label?: string
  /** Where the eyes rest, each from -1 to 1. */
  glance?: { x: number; y: number } | null
  className?: string
}

const INK = { white: '#ffffff', black: '#000000' } as const

function partsOf(root: SVGSVGElement): MascotParts {
  const one = <T extends Element>(name: string) => root.querySelector(`[data-part="${name}"]`) as T
  const all = <T extends Element>(name: string) =>
    Array.from(root.querySelectorAll(`[data-part="${name}"]`)) as T[]
  const eyes = all<SVGGElement>('eye')
  const eyePaths = all<SVGPathElement>('eye-path')
  return {
    root,
    bodies: all<SVGGElement>('body'),
    shapes: one<SVGGElement>('shapes'),
    glyph: one<SVGGElement>('glyph'),
    face: one<SVGGElement>('face'),
    eyes: [eyes[0], eyes[1]],
    eyePaths: [eyePaths[0], eyePaths[1]],
    mouth: one<SVGPathElement>('mouth'),
    effects: one<SVGGElement>('effects'),
  }
}

/**
 * A bot's mascot: a body with a face, a candlestick unless the bot picked
 * another shape, which breathes, blinks, looks at the pointer and moves with
 * what the bot is doing.
 */
export function Mascot({
  size,
  color,
  faceColor,
  shape,
  state = 'idle',
  animated,
  beat,
  label,
  glance,
  className,
}: MascotProps) {
  const id = `mascot${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const rootRef = useRef<SVGSVGElement>(null)
  const animatorRef = useRef<MascotAnimator | null>(null)

  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const animator = new MascotAnimator(partsOf(root), seedOf(id))
    animatorRef.current = animator
    return () => {
      animator.dispose()
      animatorRef.current = null
    }
  }, [id])

  const glanceX = glance?.x
  const glanceY = glance?.y
  useEffect(() => {
    animatorRef.current?.update({
      state,
      animated,
      size,
      glance: glanceX == null || glanceY == null ? null : { x: glanceX, y: glanceY },
    })
  }, [state, animated, size, glanceX, glanceY])

  const beatKind = beat?.kind
  const beatNonce = beat?.nonce
  useEffect(() => {
    if (beatKind && beatNonce != null) animatorRef.current?.beat(beatKind)
  }, [beatKind, beatNonce])

  const stops = mascotStops(color)
  const face = FACES[STATES[state].faces[0]]
  const ink = faceColor ? INK[faceColor] : '#000000'
  const body = BODY_SHAPES[bodyShapeOf(shape)]
  const faceGroup = (
    <g transform={faceTransform(body.face, [FACE_CENTRE.x, FACE_CENTRE.y])}>
      <g data-part="face" stroke={ink} strokeLinecap="round" fill="none">
        <g data-part="eye">
          <path data-part="eye-path" d={eyePath(face.left)} strokeWidth={face.left.w} />
        </g>
        <g data-part="eye">
          <path data-part="eye-path" d={eyePath(face.right)} strokeWidth={face.right.w} />
        </g>
        <path data-part="mouth" d={mouthPath(face.mouth)} strokeWidth={MOUTH_STROKE} />
      </g>
    </g>
  )

  return (
    <svg
      ref={rootRef}
      viewBox={VIEW_BOX}
      width={size}
      height={size}
      className={cn('shrink-0 overflow-visible', className)}
      role={label ? 'img' : undefined}
      aria-label={label || undefined}
      aria-hidden={label ? undefined : true}
      data-mascot-state={state}
      data-mascot-shape={bodyShapeOf(shape)}
    >
      <defs>
        <linearGradient
          id={`${id}-fill`}
          gradientUnits="userSpaceOnUse"
          x1="200"
          y1="20"
          x2="40"
          y2="230"
        >
          <stop offset="0" stopColor={stops[0]} />
          <stop offset="0.55" stopColor={stops[1]} />
          <stop offset="1" stopColor={stops[2]} />
        </linearGradient>
        <radialGradient
          id={`${id}-shine`}
          gradientUnits="userSpaceOnUse"
          cx={SHINE.cx}
          cy={SHINE.cy}
          r={SHINE.r}
        >
          <stop offset="0" stopColor="#ffffff" stopOpacity={0.42} />
          <stop offset="1" stopColor="#ffffff" stopOpacity={0} />
        </radialGradient>
        <mask
          id={`${id}-cut`}
          maskUnits="userSpaceOnUse"
          x={PAINT.origin}
          y={PAINT.origin}
          width={PAINT.span}
          height={PAINT.span}
        >
          <g data-part="body">
            <g data-part="shapes" fill="#ffffff">
              <path d={body.d} />
            </g>
            <g data-part="glyph" opacity={0}>
              <line
                x1={BANG.bar.x1}
                y1={BANG.bar.y1}
                x2={BANG.bar.x2}
                y2={BANG.bar.y2}
                strokeWidth={BANG.bar.width}
                stroke="#ffffff"
                strokeLinecap="round"
              />
              <circle {...BANG.dot} fill="#ffffff" />
            </g>
            {faceColor ? null : faceGroup}
          </g>
        </mask>
      </defs>
      <g mask={`url(#${id}-cut)`}>
        <rect
          x={PAINT.origin}
          y={PAINT.origin}
          width={PAINT.span}
          height={PAINT.span}
          fill={`url(#${id}-fill)`}
        />
        <rect
          x={PAINT.origin}
          y={PAINT.origin}
          width={PAINT.span}
          height={PAINT.span}
          fill={`url(#${id}-shine)`}
        />
      </g>
      {faceColor ? <g data-part="body">{faceGroup}</g> : null}
      <g data-part="effects" />
    </svg>
  )
}

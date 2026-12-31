import { CENTRE, GROUND } from './body'
import { register, type Ticket } from './clock'
import { eyePath, FACES, type Face, mixFace, mouthPath } from './face'
import {
  BEAT_MS,
  BEATS,
  BLINK_MS,
  between,
  blinkAt,
  bodyPose,
  isBrisk,
  type MascotBeat,
  type MascotState,
  mixPose,
  type Pose,
  REST,
  type Seed,
  STATES,
  springStep,
} from './motion'

/** The SVG elements a mascot draws into. */
export interface MascotParts {
  root: SVGSVGElement
  /** Every group that carries the body's pose: the cut-out, and a face drawn over it. */
  bodies: readonly SVGGElement[]
  shapes: SVGGElement
  glyph: SVGGElement
  face: SVGGElement
  eyes: readonly [SVGGElement, SVGGElement]
  eyePaths: readonly [SVGPathElement, SVGPathElement]
  mouth: SVGPathElement
  effects: SVGGElement
}

export interface MascotSettings {
  state: MascotState
  /** Overrides whether the state animates; unset follows the state. */
  animated?: boolean
  size: number
  /** Where the eyes rest when nothing else draws them, each from -1 to 1. */
  glance?: { x: number; y: number } | null
}

interface Confetto {
  born: number
  angle: number
  colour: string
  length: number
  width: number
  turn: number
  line: SVGLineElement
}

const FAST_MS = 1000 / 60
const GENTLE_MS = 1000 / 30
const BLEND_OMEGA = 14
const MORPH_OMEGA = 14
const LOOK_EASE = 0.86
const LEAN_DEGREES = 3
const LOOK_X = 12
const LOOK_Y = 8
const SPIN_SLIDE = 46
const HOVER_BLINK: readonly [number, number] = [3000, 6000]
const FIRST_HOVER_BLINK: readonly [number, number] = [250, 700]
const EFFECTS_FROM_PX = 36
const CONFETTI = { count: 14, period: 1500, life: 1200, origin: 72, spread: 52 }
const CONFETTI_COLOURS = [
  '#f472b6',
  '#c084fc',
  '#818cf8',
  '#38bdf8',
  '#34d399',
  '#facc15',
  '#fb7185',
]
const BANG = { period: 2600, hold: 1100, ramp: 200 }
const SVG = 'http://www.w3.org/2000/svg'
const SCOPE = 'a, button, [role="button"], [role="link"], [role="option"], [role="menuitem"]'

const written = new WeakMap<Element, Map<string, string>>()

function put(element: Element, name: string, value: string): void {
  let values = written.get(element)
  if (!values) {
    values = new Map()
    written.set(element, values)
  }
  if (values.get(name) === value) return
  values.set(name, value)
  element.setAttribute(name, value)
}

function fixed(value: number): string {
  return (Math.round(value * 100) / 100).toString()
}

export function poseTransform(pose: Pose): string {
  const { x: cx, y: cy } = CENTRE
  const { x: gx, y: gy } = GROUND
  return (
    `translate(${fixed(pose.x)} ${fixed(pose.y)}) rotate(${fixed(pose.rotate)} ${cx} ${cy}) ` +
    `translate(${cx} ${cy}) scale(${fixed(pose.scale)}) translate(${-cx} ${-cy}) ` +
    `translate(${gx} ${gy}) scale(${fixed(pose.sx)} ${fixed(pose.sy)}) translate(${-gx} ${-gy})`
  )
}

function prefersReducedMotion(): MediaQueryList | null {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)')
    : null
}

export class MascotAnimator {
  private settings: MascotSettings
  private readonly ticket: Ticket
  private readonly motionQuery = prefersReducedMotion()
  private readonly scope: Element
  private reduced: boolean
  private last = 0

  private shown: MascotState | null = null
  private since = 0
  private beatState: MascotState | null = null
  private beatUntil = 0

  private face: Face
  private faceFrom: Face
  private faceTo: Face
  private morph = 1
  private morphSpeed = 0
  private nextFaceAt = Number.POSITIVE_INFINITY

  private blinkFrom = Number.NEGATIVE_INFINITY
  private nextBlinkAt = Number.POSITIVE_INFINITY

  private mode = ''
  private pose: Pose = REST
  private blendFrom: Pose = REST
  private blend = 1
  private blendSpeed = 0

  private look = { x: 0, y: 0 }
  private pointer: { x: number; y: number } | null = null
  private hovered = false

  private spinFrom = Number.NEGATIVE_INFINITY
  private spinMs = 0

  private confetti: Confetto[] = []
  private nextConfettiAt = 0

  private readonly parts: MascotParts
  private readonly seed: Seed

  constructor(parts: MascotParts, seed: Seed) {
    this.parts = parts
    this.seed = seed
    this.settings = { state: 'idle', size: 0 }
    this.reduced = this.motionQuery?.matches ?? false
    this.face = FACES[STATES.idle.faces[0]]
    this.faceFrom = this.face
    this.faceTo = this.face
    this.scope = parts.root.closest(SCOPE) ?? parts.root
    this.ticket = register(parts.root, (now) => this.frame(now))
    this.scope.addEventListener('pointerenter', this.onEnter as EventListener)
    this.scope.addEventListener('pointerleave', this.onLeave as EventListener)
    this.motionQuery?.addEventListener('change', this.onMotionPreference)
    this.ticket.wake()
  }

  update(settings: MascotSettings): void {
    this.settings = settings
    this.ticket.wake()
  }

  beat(kind: MascotBeat): void {
    const spec = BEATS[kind]
    const now = performance.now()
    this.beatState = spec.state
    this.beatUntil = now + BEAT_MS
    if (spec.spin && !this.reduced) {
      this.spinFrom = now
      this.spinMs = spec.spin
    }
    if (spec.blink) this.nextBlinkAt = now
    this.ticket.wake()
  }

  dispose(): void {
    this.ticket.dispose()
    this.scope.removeEventListener('pointerenter', this.onEnter as EventListener)
    this.scope.removeEventListener('pointerleave', this.onLeave as EventListener)
    document.removeEventListener('pointermove', this.onMove)
    this.motionQuery?.removeEventListener('change', this.onMotionPreference)
    for (const piece of this.confetti) piece.line.remove()
    this.confetti = []
  }

  private readonly onMotionPreference = (event: MediaQueryListEvent) => {
    this.reduced = event.matches
    this.ticket.wake()
  }

  private readonly onEnter = (event: PointerEvent) => {
    if (event.pointerType === 'touch') return
    this.hovered = true
    this.pointer = { x: event.clientX, y: event.clientY }
    this.nextBlinkAt = performance.now() + between(FIRST_HOVER_BLINK)
    document.addEventListener('pointermove', this.onMove)
    this.ticket.wake()
  }

  private readonly onLeave = () => {
    this.hovered = false
    this.pointer = null
    document.removeEventListener('pointermove', this.onMove)
    this.ticket.wake()
  }

  private readonly onMove = (event: PointerEvent) => {
    this.pointer = { x: event.clientX, y: event.clientY }
    this.ticket.wake()
  }

  private current(now: number): MascotState {
    if (this.beatState && now < this.beatUntil) return this.beatState
    this.beatState = null
    return this.settings.state
  }

  private frame(now: number): number {
    const seconds = this.last ? (now - this.last) / 1000 : 0
    this.last = now
    const state = this.current(now)
    const spec = STATES[state]
    const live = this.settings.animated ?? (spec.active || this.beatState != null)
    const engaged = !this.reduced && (live || this.hovered)
    const hoverOnly = engaged && !live

    if (state !== this.shown) {
      const resting = FACES[spec.faces[0]]
      if (this.shown === null) {
        this.face = resting
        this.faceFrom = resting
        this.faceTo = resting
      } else {
        this.setFace(resting)
      }
      this.shown = state
      this.since = now
      this.nextFaceAt = now + between(spec.faceEvery)
      if (spec.blinkEvery && !hoverOnly) this.nextBlinkAt = now + between(spec.blinkEvery)
    }

    const mode = `${state}|${engaged}|${hoverOnly}`
    if (mode !== this.mode) {
      this.mode = mode
      this.blendFrom = this.pose
      this.blend = this.reduced ? 1 : 0
      this.blendSpeed = 0
    }

    const target = engaged
      ? bodyPose(
          hoverOnly ? { ...STATES.idle.motion, tilt: spec.motion.tilt } : spec.motion,
          this.seed,
          now,
          this.since
        )
      : { ...REST, rotate: spec.motion.tilt ?? 0 }
    if (this.blend < 1) {
      ;[this.blend, this.blendSpeed] = springStep(
        this.blend,
        this.blendSpeed,
        1,
        BLEND_OMEGA,
        seconds
      )
      if (this.blend > 0.999) this.blend = 1
    }
    this.pose = this.blend < 1 ? mixPose(this.blendFrom, target, this.blend) : target

    if (engaged && live && now >= this.nextFaceAt && spec.faces.length > 1) {
      const choices = spec.faces.filter((name) => FACES[name] !== this.faceTo)
      this.setFace(FACES[choices[Math.floor(Math.random() * choices.length)]])
      this.nextFaceAt = now + between(spec.faceEvery)
    }
    if (this.morph < 1) {
      if (this.reduced) {
        this.morph = 1
      } else {
        ;[this.morph, this.morphSpeed] = springStep(
          this.morph,
          this.morphSpeed,
          1,
          MORPH_OMEGA,
          seconds
        )
        if (this.morph > 0.999) this.morph = 1
      }
      this.face = mixFace(this.faceFrom, this.faceTo, this.morph)
    }

    const blinks = engaged ? (hoverOnly ? HOVER_BLINK : spec.blinkEvery) : null
    if (blinks && now >= this.nextBlinkAt) {
      this.blinkFrom = now
      this.nextBlinkAt = now + between(blinks)
    }
    const eyesOpen = blinkAt(now - this.blinkFrom)

    const lookTarget = this.lookTarget()
    const ease = 1 - LOOK_EASE ** (seconds * 60)
    this.look = {
      x: this.look.x + (lookTarget.x - this.look.x) * ease,
      y: this.look.y + (lookTarget.y - this.look.y) * ease,
    }
    const lookSettled =
      Math.abs(lookTarget.x - this.look.x) < 0.002 && Math.abs(lookTarget.y - this.look.y) < 0.002
    if (lookSettled) this.look = lookTarget

    const spinning = now - this.spinFrom < this.spinMs
    const bang = engaged && live && spec.effect === 'bang' ? this.bangAt(now) : 0
    const showsEffects = engaged && live && this.settings.size > EFFECTS_FROM_PX
    this.drawConfetti(now, showsEffects && spec.effect === 'confetti')

    this.draw(eyesOpen, spinning ? (now - this.spinFrom) / this.spinMs : 0, bang)

    const busy =
      this.blend < 1 ||
      this.morph < 1 ||
      now - this.blinkFrom < BLINK_MS ||
      spinning ||
      !lookSettled ||
      this.confetti.length > 0 ||
      bang > 0
    if (!engaged && !busy) return Number.POSITIVE_INFINITY
    if (busy || this.hovered || isBrisk(spec.motion, this.settings.size)) return now + FAST_MS
    const next = now + (this.settings.size <= 64 ? GENTLE_MS : FAST_MS)
    return Math.min(next, this.nextBlinkAt)
  }

  private setFace(face: Face): void {
    this.faceFrom = this.face
    this.faceTo = face
    this.morph = 0
    this.morphSpeed = 0
  }

  private lookTarget(): { x: number; y: number } {
    if (this.reduced) return { x: 0, y: 0 }
    if (this.hovered && this.pointer) {
      const box = this.parts.root.getBoundingClientRect()
      const reach = Math.max(box.width, 1) * 2
      let x = (this.pointer.x - (box.left + box.width / 2)) / reach
      let y = (this.pointer.y - (box.top + box.height / 2)) / reach
      const length = Math.hypot(x, y)
      if (length > 1) {
        x /= length
        y /= length
      }
      return { x, y }
    }
    return this.settings.glance ?? { x: 0, y: 0 }
  }

  private bangAt(now: number): number {
    const into = (now - this.since) % BANG.period
    const start = BANG.period - BANG.hold
    if (into < start) return 0
    const t = into - start
    return Math.min(1, t / BANG.ramp, (BANG.hold - t) / BANG.ramp)
  }

  private draw(eyesOpen: number, spin: number, bang: number): void {
    const { bodies, shapes, glyph, face, eyes, eyePaths, mouth } = this.parts
    const pose = poseTransform({
      ...this.pose,
      rotate: this.pose.rotate + this.look.x * LEAN_DEGREES,
    })
    for (const body of bodies) put(body, 'transform', pose)

    const angle = spin * 2 * Math.PI
    const across = Math.cos(angle)
    const shiftX = this.look.x * LOOK_X + this.pose.look + SPIN_SLIDE * Math.sin(angle)
    const shiftY = this.look.y * LOOK_Y
    put(
      face,
      'transform',
      `translate(${fixed(shiftX)} ${fixed(shiftY)}) translate(${CENTRE.x} ${CENTRE.y}) ` +
        `scale(${fixed(Math.max(Math.abs(across), 0.02))} 1) translate(${-CENTRE.x} ${-CENTRE.y})`
    )
    put(face, 'opacity', fixed(across < 0.05 ? 0 : 1 - bang))

    const sides = [this.face.left, this.face.right] as const
    sides.forEach((eye, index) => {
      put(
        eyes[index],
        'transform',
        `translate(${fixed(eye.x)} ${fixed(eye.y)}) scale(1 ${fixed(eyesOpen)}) translate(${fixed(-eye.x)} ${fixed(-eye.y)})`
      )
      put(eyePaths[index], 'd', eyePath(eye))
      put(eyePaths[index], 'stroke-width', fixed(eye.w))
    })
    put(mouth, 'd', mouthPath(this.face.mouth))

    put(shapes, 'opacity', fixed(1 - bang))
    put(glyph, 'opacity', fixed(bang))
    const grow = 0.72 + 0.28 * bang
    put(
      glyph,
      'transform',
      `translate(${CENTRE.x} ${CENTRE.y}) scale(${fixed(grow)}) translate(${-CENTRE.x} ${-CENTRE.y})`
    )
  }

  private drawConfetti(now: number, on: boolean): void {
    if (on && now >= this.nextConfettiAt) {
      this.nextConfettiAt = now + CONFETTI.period
      for (let index = 0; index < CONFETTI.count; index++) {
        const line = document.createElementNS(SVG, 'line')
        line.setAttribute('stroke-linecap', 'round')
        this.parts.effects.append(line)
        this.confetti.push({
          born: now,
          angle: Math.random() * 2 * Math.PI,
          colour: CONFETTI_COLOURS[index % CONFETTI_COLOURS.length],
          length: 11 + Math.random() * 12,
          width: 4 + Math.random() * 2.4,
          turn: (Math.random() - 0.5) * 4,
          line,
        })
      }
    }
    if (!on) this.nextConfettiAt = 0
    this.confetti = this.confetti.filter((piece) => {
      const t = (now - piece.born) / CONFETTI.life
      if (t >= 1) {
        piece.line.remove()
        return false
      }
      const out = CONFETTI.origin + CONFETTI.spread * (1 - (1 - t) * (1 - t))
      const x = CENTRE.x + Math.cos(piece.angle) * out
      const y = CENTRE.y + Math.sin(piece.angle) * out + 34 * t * t
      const heading = piece.angle + piece.turn * t
      const dx = (Math.cos(heading) * piece.length) / 2
      const dy = (Math.sin(heading) * piece.length) / 2
      piece.line.setAttribute('x1', fixed(x - dx))
      piece.line.setAttribute('y1', fixed(y - dy))
      piece.line.setAttribute('x2', fixed(x + dx))
      piece.line.setAttribute('y2', fixed(y + dy))
      piece.line.setAttribute('stroke', piece.colour)
      piece.line.setAttribute('stroke-width', fixed(piece.width))
      piece.line.setAttribute('opacity', fixed(Math.min(1, t / 0.12) * (1 - t)))
      return true
    })
  }
}

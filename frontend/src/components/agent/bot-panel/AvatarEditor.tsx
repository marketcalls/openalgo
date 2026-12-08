import { useEffect, useRef, useState } from 'react'
import { COLOR_NAMES, isCustomColor, mascotStops } from '@/lib/agent/mascot/palette'
import { BODY_SHAPE_IDS, BODY_SHAPES, type BodyShapeId } from '@/lib/agent/mascot/shapes'
import { cn } from '@/lib/utils'
import { BotAvatar } from '../BotAvatar'

export type FaceInk = 'white' | 'black' | null

const FACES: { value: FaceInk; label: string }[] = [
  { value: null, label: 'Cut out' },
  { value: 'white', label: 'White' },
  { value: 'black', label: 'Black' },
]

const RAINBOW =
  'conic-gradient(#ff3b30, #ff9500, #ffcc00, #34c759, #00c7be, #007aff, #af52de, #ff2d55, #ff3b30)'

/** How long a dragged custom colour must hold before it is saved, in ms. */
const CUSTOM_SETTLE_MS = 400

interface AvatarEditorProps {
  color: string
  face: FaceInk
  shape: BodyShapeId
  onColor: (color: string) => void
  onFace: (face: FaceInk) => void
  onShape: (shape: BodyShapeId) => void
  onReset: () => void
  onClose: () => void
}

/** Pick a mascot's shape, its colour and the ink of its face. */
export function AvatarEditor({
  color,
  face,
  shape,
  onColor,
  onFace,
  onShape,
  onReset,
  onClose,
}: AvatarEditorProps) {
  return (
    <>
      <div className="fixed inset-0 z-20" aria-hidden onClick={onClose} />
      <dialog
        open
        aria-label="Edit avatar"
        className="menu-in absolute m-0 w-auto text-foreground inset-x-[-5px] top-[80px] z-30 origin-top rounded-2xl border border-foreground/[0.08] bg-popover p-3 text-left shadow-2xl"
      >
        <ShapeGrid shape={shape} color={color} face={face} onShape={onShape} />
        <p className="mt-4 mb-2 text-[12px] font-medium text-muted-foreground">Colour</p>
        <div className="flex flex-wrap gap-2.5">
          {COLOR_NAMES.map((name) => (
            <ColorSwatch key={name} name={name} picked={color === name} onPick={onColor} />
          ))}
          <CustomColor color={color} onPick={onColor} />
        </div>
        <p className="mt-4 mb-2 text-[12px] font-medium text-muted-foreground">Face</p>
        <fieldset
          aria-label="Face"
          className="m-0 flex min-w-0 gap-0.5 rounded-full border-0 bg-foreground/[0.05] p-[3px]"
        >
          {FACES.map((item) => (
            <button
              key={item.label}
              type="button"
              aria-pressed={face === item.value}
              onClick={() => onFace(item.value)}
              className={cn(
                'h-7 flex-1 rounded-full text-[13px]',
                face === item.value
                  ? 'bg-foreground/[0.12] font-medium'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {item.label}
            </button>
          ))}
        </fieldset>
        <div className="mt-3 flex justify-between">
          <button
            type="button"
            onClick={onReset}
            className="rounded-lg px-2 py-1 text-[13px] text-muted-foreground hover:bg-foreground/[0.05] hover:text-foreground"
          >
            Reset
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-3 py-1 text-[13px] font-medium hover:bg-foreground/[0.05]"
          >
            Done
          </button>
        </div>
      </dialog>
    </>
  )
}

/** Every body a mascot can wear, each drawn in the bot's own colour and face. */
export function ShapeGrid({
  shape,
  color,
  face,
  onShape,
}: {
  shape: BodyShapeId
  color: string
  face: FaceInk
  onShape: (shape: BodyShapeId) => void
}) {
  return (
    <fieldset aria-label="Shape" className="m-0 grid min-w-0 grid-cols-5 gap-1.5 border-0 p-0">
      {BODY_SHAPE_IDS.map((id) => (
        <button
          key={id}
          type="button"
          aria-label={`${BODY_SHAPES[id].name} shape`}
          aria-pressed={shape === id}
          title={BODY_SHAPES[id].name}
          onClick={() => onShape(id)}
          className={cn(
            'flex h-[58px] items-center justify-center rounded-xl focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
            shape === id
              ? 'bg-foreground/[0.08] ring-[1.5px] ring-foreground/25 ring-inset'
              : 'hover:bg-foreground/[0.05]'
          )}
        >
          <BotAvatar color={color} faceColor={face} shape={id} size={40} animated={false} />
        </button>
      ))}
    </fieldset>
  )
}

export function ColorSwatch({
  name,
  picked,
  onPick,
}: {
  name: string
  picked: boolean
  onPick: (name: string) => void
}) {
  const [light, middle, dark] = mascotStops(name)
  return (
    <button
      type="button"
      onClick={() => onPick(name)}
      aria-label={`Use ${name}`}
      aria-pressed={picked}
      className={cn(
        'size-6 rounded-full ring-offset-2 ring-offset-popover focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
        picked && 'ring-2 ring-foreground/80'
      )}
      style={{
        background: `radial-gradient(circle at 34% 26%, ${light} 0%, ${middle} 55%, ${dark} 100%)`,
      }}
    />
  )
}

function CustomColor({ color, onPick }: { color: string; onPick: (color: string) => void }) {
  const custom = isCustomColor(color)
  const [shown, setShown] = useState(custom ? color : '#888888')
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current)
    },
    []
  )

  const pick = (next: string) => {
    setShown(next)
    if (timer.current) clearTimeout(timer.current)
    timer.current = setTimeout(() => onPick(next), CUSTOM_SETTLE_MS)
  }

  return (
    <label
      className={cn(
        'relative size-6 cursor-pointer rounded-full p-[3px] ring-offset-2 ring-offset-popover focus-within:ring-2 focus-within:ring-ring',
        custom && 'ring-2 ring-foreground/80'
      )}
      style={{ background: RAINBOW }}
      title="Pick a custom colour"
    >
      <span
        className="block size-full rounded-full border border-popover"
        style={{ background: custom ? shown : 'var(--popover)' }}
      />
      <input
        type="color"
        aria-label="Pick a custom colour"
        value={shown}
        onChange={(event) => pick(event.target.value)}
        className="absolute inset-0 size-full cursor-pointer opacity-0"
      />
    </label>
  )
}

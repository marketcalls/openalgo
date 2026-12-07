import { Pencil } from 'lucide-react'
import { type KeyboardEvent, useCallback, useState } from 'react'
import type { BotValues } from '@/api/agent'
import type { MascotBeatCue, MascotState } from '@/lib/agent/mascot/motion'
import { bodyShapeOf } from '@/lib/agent/mascot/shapes'
import { BotAvatar } from '../BotAvatar'
import { AvatarEditor, type FaceInk } from './AvatarEditor'

/** What the panel shows of a bot; the built-in bot has no id and nothing to edit. */
export interface PanelBot {
  id: number | null
  name: string
  description: string | null
  color: string | null
  face_color: FaceInk
  shape: string | null
}

const NAME_CHARS = 80
const JOB_CHARS = 300
const RESET_LOOK: BotValues = { color: 'green', face_color: null, shape: null }

interface PanelHeroProps {
  bot: PanelBot
  state: MascotState
  beat: MascotBeatCue | null
  editorOpen: boolean
  onToggleEditor: () => void
  onPatch: (values: BotValues) => void
}

export function PanelHero({
  bot,
  state,
  beat,
  editorOpen,
  onToggleEditor,
  onPatch,
}: PanelHeroProps) {
  const editable = bot.id !== null
  const avatar = (
    <BotAvatar
      color={bot.color}
      faceColor={bot.face_color}
      shape={bot.shape}
      size={64}
      state={state}
      beat={beat}
    />
  )
  return (
    <div className="relative mt-3.5 flex flex-col items-center text-center">
      {editable ? (
        <button
          type="button"
          aria-label="Edit avatar"
          aria-expanded={editorOpen}
          onClick={onToggleEditor}
          className="group relative rounded-[18px] focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          {avatar}
          <span
            aria-hidden
            className="absolute inset-0 flex items-center justify-center rounded-[18px] bg-black/0 text-white opacity-0 transition-[opacity,background-color] group-hover:bg-black/40 group-hover:opacity-100 group-focus-visible:bg-black/40 group-focus-visible:opacity-100 motion-reduce:transition-none"
          >
            <Pencil className="size-5" />
          </span>
        </button>
      ) : (
        avatar
      )}
      <h2 className="mt-2 flex max-w-full justify-center">
        {editable ? (
          <InlineText
            label="Name"
            value={bot.name}
            maxLength={NAME_CHARS}
            required
            onSave={(name) => onPatch({ name })}
            className="text-[17px] leading-6 font-medium"
            inputClassName="w-[220px] text-[17px] leading-6 font-medium"
          />
        ) : (
          <span className="truncate px-1.5 text-[17px] leading-6 font-medium">{bot.name}</span>
        )}
      </h2>
      {editable ? (
        <InlineText
          label="Job"
          value={bot.description ?? ''}
          placeholder="What it does"
          maxLength={JOB_CHARS}
          onSave={(description) => onPatch({ description: description || null })}
          className="mt-px text-[13px] text-muted-foreground"
          inputClassName="mt-[3px] w-[200px] text-[13px]"
        />
      ) : (
        <p className="mt-px px-1.5 text-[13px] text-muted-foreground">
          Every chat without a bot of its own
        </p>
      )}
      {editorOpen && editable ? (
        <AvatarEditor
          color={bot.color ?? 'green'}
          face={bot.face_color}
          shape={bodyShapeOf(bot.shape)}
          onColor={(color) => onPatch({ color })}
          onFace={(face_color) => onPatch({ face_color })}
          onShape={(shape) => onPatch({ shape })}
          onReset={() => onPatch(RESET_LOOK)}
          onClose={onToggleEditor}
        />
      ) : null}
    </div>
  )
}

interface InlineTextProps {
  label: string
  value: string
  placeholder?: string
  maxLength: number
  required?: boolean
  onSave: (value: string) => void
  className: string
  inputClassName: string
}

/** Text that turns into a field when clicked: Enter or leaving saves, Escape cancels. */
function InlineText({
  label,
  value,
  placeholder,
  maxLength,
  required = false,
  onSave,
  className,
  inputClassName,
}: InlineTextProps) {
  const [draft, setDraft] = useState<string | null>(null)
  const focus = useCallback((input: HTMLInputElement | null) => {
    input?.focus()
    input?.select()
  }, [])

  const commit = () => {
    if (draft === null) return
    const next = draft.trim()
    setDraft(null)
    if ((required && !next) || next === value) return
    onSave(next)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      commit()
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      setDraft(null)
    }
  }

  if (draft !== null) {
    return (
      <input
        ref={focus}
        aria-label={label}
        value={draft}
        maxLength={maxLength}
        placeholder={placeholder}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={onKeyDown}
        onBlur={commit}
        className={`max-w-full rounded-lg border border-ring bg-background px-2 py-[3px] text-center outline-none ${inputClassName}`}
      />
    )
  }
  return (
    <button
      type="button"
      onClick={() => setDraft(value)}
      aria-label={`${label}: ${value || placeholder || 'none'}. Edit`}
      className={`group/text relative inline-flex max-w-full items-center rounded-lg px-1.5 hover:bg-foreground/[0.04] ${className}`}
    >
      <span className={value ? 'min-w-0 truncate' : 'min-w-0 truncate opacity-70'}>
        {value || placeholder}
      </span>
      <Pencil
        aria-hidden
        className="absolute -right-4 size-[13px] shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/text:opacity-100 group-focus-visible/text:opacity-100"
      />
    </button>
  )
}

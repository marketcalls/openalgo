import { AlertCircle } from 'lucide-react'
import { useRef, useState } from 'react'
import type { BotValues } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import type { MascotBeatCue } from '@/lib/agent/mascot/motion'
import { COLOR_NAMES } from '@/lib/agent/mascot/palette'
import { type BodyShapeId, DEFAULT_BODY_SHAPE } from '@/lib/agent/mascot/shapes'
import { BotAvatar } from '../BotAvatar'
import { ColorSwatch, ShapeGrid } from './AvatarEditor'

const NAME_CHARS = 80

interface CreateBotDialogProps {
  open: boolean
  /** The name a bot gets when the field is left empty. */
  suggestedName: string
  /** The colour it starts on: one no other bot wears. */
  suggestedColor: string
  creating: boolean
  /** Why the last create failed, shown in the dialog so nothing picked is lost. */
  error: string | null
  onCreate: (values: BotValues) => void
  /** A bot file was chosen to import instead. Absent, the dialog offers no import. */
  onImportFile?: (file: File) => void
  onOpenChange: (open: boolean) => void
}

/** Name a new bot and pick its shape and colour, watching it as it changes. */
export function CreateBotDialog({ open, onOpenChange, ...rest }: CreateBotDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-[min(400px,calc(100%-2rem))] gap-0 p-5 sm:max-w-[400px]"
        showCloseButton={false}
      >
        {open ? <CreateBotForm {...rest} onCancel={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function CreateBotForm({
  suggestedName,
  suggestedColor,
  creating,
  error,
  onCreate,
  onImportFile,
  onCancel,
}: Omit<CreateBotDialogProps, 'open' | 'onOpenChange'> & { onCancel: () => void }) {
  const [name, setName] = useState('')
  const [color, setColor] = useState(suggestedColor)
  const [shape, setShape] = useState<BodyShapeId>(DEFAULT_BODY_SHAPE)
  const [beat, setBeat] = useState<MascotBeatCue | null>(null)
  const cheer = () => setBeat((last) => ({ kind: 'customize', nonce: (last?.nonce ?? 0) + 1 }))

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        onCreate({ name: name.trim() || suggestedName, color, shape })
      }}
    >
      <DialogHeader className="items-center text-center sm:text-center">
        <DialogTitle className="text-[15px]">Create a new bot</DialogTitle>
        <DialogDescription className="sr-only">
          Name the bot and pick its shape and colour.
        </DialogDescription>
      </DialogHeader>
      <div className="mt-4 flex justify-center">
        <BotAvatar
          name={name.trim() || suggestedName}
          labelled
          color={color}
          shape={shape}
          size={96}
          beat={beat}
        />
      </div>
      <Input
        aria-label="Name"
        value={name}
        placeholder={suggestedName}
        maxLength={NAME_CHARS}
        onChange={(event) => setName(event.target.value)}
        className="mt-4 text-center"
      />
      <p className="mt-4 mb-2 text-[12px] font-medium text-muted-foreground">Shape</p>
      <ShapeGrid
        shape={shape}
        color={color}
        face={null}
        onShape={(next) => {
          setShape(next)
          cheer()
        }}
      />
      <p className="mt-4 mb-2 text-[12px] font-medium text-muted-foreground">Colour</p>
      <fieldset
        aria-label="Colour"
        className="m-0 grid grid-cols-6 justify-items-center gap-y-2.5 border-0 p-0 sm:flex sm:flex-wrap sm:justify-center sm:gap-1.5"
      >
        {COLOR_NAMES.map((item) => (
          <ColorSwatch
            key={item}
            name={item}
            picked={color === item}
            onPick={(next) => {
              setColor(next)
              cheer()
            }}
          />
        ))}
      </fieldset>
      {error ? (
        <p
          role="alert"
          className="mt-4 flex items-start gap-1.5 text-sm leading-relaxed text-destructive"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>{error}</span>
        </p>
      ) : null}
      <DialogFooter className="mt-5 flex-row justify-end gap-2">
        {onImportFile ? <ImportFileButton onFile={onImportFile} /> : null}
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" disabled={creating}>
          Create
        </Button>
      </DialogFooter>
    </form>
  )
}

function ImportFileButton({ onFile }: { onFile: (file: File) => void }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        className="mr-auto text-muted-foreground"
        onClick={() => input.current?.click()}
      >
        Import a file
      </Button>
      <input
        ref={input}
        type="file"
        accept=".zip,.json,application/zip,application/json"
        aria-label="Bot file"
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) onFile(file)
        }}
      />
    </>
  )
}

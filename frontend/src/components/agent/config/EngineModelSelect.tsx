import type { EngineSnapshot } from '@/api/agentEngines'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  chosenSignIn,
  ITS_DEFAULT,
  modelGroups,
  modelName,
  signInFailure,
} from './engineModelChoice'

export interface EngineModelSelectProps {
  engine: EngineSnapshot
  id: string
  value: string
  onValueChange: (value: string) => void
}

/** The engine's own default and every model it lists, by sign-in with each
 * sign-in's last failure, its default marked, and `value` when the engine no
 * longer lists it. */
export function EngineModelSelect({ engine, id, value, onValueChange }: EngineModelSelectProps) {
  const options = engine.models?.options ?? []
  const listedDefault = engine.models?.default ?? null
  const unlisted = value !== ITS_DEFAULT && !options.some((model) => model.id === value)
  return (
    <Select value={value} onValueChange={onValueChange}>
      <SelectTrigger id={id} className="w-72 max-w-full">
        <SelectValue>
          {value === ITS_DEFAULT
            ? 'Its default model'
            : `${modelName(engine, value)}${unlisted ? ' (not listed now)' : ''}`}
        </SelectValue>
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ITS_DEFAULT}>Its default model</SelectItem>
        {unlisted ? (
          <SelectItem value={value}>{`${modelName(engine, value)} (not listed now)`}</SelectItem>
        ) : null}
        {modelGroups(options).map((group) => {
          const failure = signInFailure(engine, group.name)
          const items = group.models.map((model) => (
            <SelectItem key={model.id} value={model.id}>
              {model.id === listedDefault ? `${model.label} (default)` : model.label}
            </SelectItem>
          ))
          if (!group.name) return items
          return (
            <SelectGroup key={group.name}>
              <SelectLabel>{failure ? `${group.name} (${failure.words})` : group.name}</SelectLabel>
              {items}
            </SelectGroup>
          )
        })}
      </SelectContent>
    </Select>
  )
}

/** Why the chosen model's sign-in failed on its last chat, before it is used. */
export function ChosenSignInNote({ engine, value }: { engine: EngineSnapshot; value: string }) {
  const signIn = chosenSignIn(engine, value)
  if (!signIn) return null
  return (
    <p className="text-sm text-muted-foreground">
      {`${signIn.name}: ${signIn.failure.words} on its last chat. Choose a model from another sign-in, or check that sign-in first.`}
    </p>
  )
}

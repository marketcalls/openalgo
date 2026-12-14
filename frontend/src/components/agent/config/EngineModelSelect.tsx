import type { EngineSnapshot } from '@/api/agentEngines'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { ITS_DEFAULT } from './engineModelChoice'

export interface EngineModelSelectProps {
  engine: EngineSnapshot
  id: string
  value: string
  onValueChange: (value: string) => void
}

/** The engine's own default and every model it lists, its default marked. */
export function EngineModelSelect({ engine, id, value, onValueChange }: EngineModelSelectProps) {
  const options = engine.models?.options ?? []
  const listedDefault = engine.models?.default ?? null
  return (
    <Select value={value} onValueChange={onValueChange}>
      <SelectTrigger id={id} className="w-64 max-w-full">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ITS_DEFAULT}>Its default model</SelectItem>
        {options.map((model) => (
          <SelectItem key={model.id} value={model.id}>
            {model.id === listedDefault ? `${model.label} (default)` : model.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentQueryKeys } from '@/api/agent'
import {
  addEngineModel,
  type EngineSnapshot,
  type EnginesListing,
  engineErrorMessage,
  engineQueryKeys,
  setEngineEnabled,
} from '@/api/agentEngines'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'

/** The select value for the engine's own default; a model id never starts with a colon. */
const ITS_DEFAULT = ':default'

interface Outcome {
  ok: boolean
  text: string
}

function OutcomeLine({ outcome }: { outcome: Outcome | null }) {
  if (!outcome) return null
  if (outcome.ok) {
    return <output className="block text-xs text-muted-foreground">{outcome.text}</output>
  }
  return (
    <Alert variant="destructive">
      <AlertDescription>{outcome.text}</AlertDescription>
    </Alert>
  )
}

function withSnapshot(
  listing: EnginesListing | undefined,
  engine: EngineSnapshot
): EnginesListing | undefined {
  if (!listing) return listing
  return {
    ...listing,
    engines: listing.engines.map((row) => (row.kind === engine.kind ? engine : row)),
  }
}

function ChatSwitch({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const switchId = useId()
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const { title } = engine

  const toggle = useMutation({
    mutationFn: (enabled: boolean) => setEngineEnabled(engine.kind, enabled),
    onMutate: () => setOutcome(null),
    onSuccess: (change, enabled) => {
      queryClient.setQueryData<EnginesListing>(engineQueryKeys.list(), (listing) =>
        withSnapshot(listing, change.data)
      )
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      const fallback = enabled ? `${title} is on for chats.` : `${title} is off for chats.`
      setOutcome({ ok: true, text: change.message || fallback })
    },
    onError: (cause, enabled) =>
      setOutcome({
        ok: false,
        text: engineErrorMessage(
          cause,
          enabled
            ? `OpenAlgo could not turn ${title} on for chats.`
            : `OpenAlgo could not turn ${title} off for chats.`
        ),
      }),
  })

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Label htmlFor={switchId} className="text-sm font-medium">
          Use for chats (preview)
        </Label>
        <Switch
          id={switchId}
          checked={engine.enabled}
          disabled={toggle.isPending}
          onCheckedChange={(next) => toggle.mutate(next)}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        The safety test for this arrives in a later update, so for now OpenAlgo starts {title} with
        its own tools switched off and checks its report on every reply.
      </p>
      <OutcomeLine outcome={outcome} />
    </div>
  )
}

function AddAsModel({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const selectId = useId()
  const [choice, setChoice] = useState(ITS_DEFAULT)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const options = engine.models?.options ?? []
  const listedDefault = engine.models?.default ?? null

  const add = useMutation({
    mutationFn: (model: string | null) => addEngineModel(engine.kind, model),
    onMutate: () => setOutcome(null),
    onSuccess: (change) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      setOutcome({
        ok: true,
        text: change.message || `${change.data.display_name} is added. Pick it in the Agent chat.`,
      })
    },
    onError: (cause) =>
      setOutcome({
        ok: false,
        text: engineErrorMessage(cause, `OpenAlgo could not add ${engine.title} as a model.`),
      }),
  })

  return (
    <div className="space-y-2">
      <Label htmlFor={selectId} className="text-xs">
        Model to add
      </Label>
      <div className="flex flex-wrap items-center gap-2">
        <Select value={choice} onValueChange={setChoice}>
          <SelectTrigger id={selectId} className="w-64 max-w-full">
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
        <Button
          type="button"
          size="sm"
          disabled={add.isPending}
          onClick={() => add.mutate(choice === ITS_DEFAULT ? null : choice)}
        >
          {add.isPending ? 'Adding' : 'Add as model'}
        </Button>
      </div>
      <OutcomeLine outcome={outcome} />
    </div>
  )
}

/** The preview switch for chats and, once the engine is on, "Add as model". */
export function EngineChatPreview({ engine }: { engine: EngineSnapshot }) {
  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      <ChatSwitch engine={engine} />
      {engine.enabled ? <AddAsModel engine={engine} /> : null}
    </div>
  )
}

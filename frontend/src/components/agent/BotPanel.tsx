/**
 * A bot's settings, in a side panel: who it is, which model it runs on and what
 * it may use. The same panel makes a new bot, which exists only once saved, so
 * opening it and changing one's mind leaves nothing behind.
 *
 * A bot only narrows what its chats get. "All tools" and "All connectors" store
 * null, which also takes in whatever is added later; a chosen list stays as
 * chosen. Trading is its own switch, because the order tools answer to it and
 * to the trading switch in Agent settings, never to the tool list.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle } from 'lucide-react'
import { useId, useState } from 'react'
import {
  type AgentModel,
  agentErrorMessage,
  agentQueryKeys,
  type Bot,
  type BotToolkit,
  type BotValues,
  createBot,
  deleteBot,
  listBots,
  listModels,
  type ReasoningEffort,
  updateBot,
} from '@/api/agent'
import { getMcpConnectors, mcpQueryKeys } from '@/api/agentMcp'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { BOT_COLORS, BotAvatar, type BotColor, isBotColor } from './BotAvatar'

/** The server's caps, so the form refuses what the route would. */
export const BOT_LIMITS = { name: 80, description: 300, instructions: 6000 } as const

const DEFAULT_MODEL = 'default'
const MODEL_OWN_EFFORT = 'own'
const ALL = 'all'
const CHOSEN = 'chosen'

const EFFORTS: Array<{ value: ReasoningEffort; label: string }> = [
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
]

export interface BotPanelProps {
  open: boolean
  /** The bot to edit, or null for a new one. */
  bot: Bot | null
  onOpenChange: (open: boolean) => void
  /** After a save; `created` is true for a new bot. */
  onSaved?: (bot: Bot, created: boolean) => void
  /** After a delete. Its chats now belong to the built-in bot. */
  onDeleted?: (id: number) => void
}

export function BotPanel({ open, bot, onOpenChange, onSaved, onDeleted }: BotPanelProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
        {/* Keyed so each bot, and each new one, starts from its own values. */}
        {open && (
          <BotForm
            key={bot?.id ?? 'new'}
            bot={bot}
            onClose={() => onOpenChange(false)}
            onSaved={onSaved}
            onDeleted={onDeleted}
          />
        )}
      </SheetContent>
    </Sheet>
  )
}

interface Draft {
  name: string
  description: string
  instructions: string
  color: BotColor
  modelId: number | null
  effort: ReasoningEffort | null
  toolkits: string[] | null
  connectors: string[] | null
  mayTrade: boolean
}

function draftOf(bot: Bot | null): Draft {
  return {
    name: bot?.name ?? '',
    description: bot?.description ?? '',
    instructions: bot?.instructions ?? '',
    color: isBotColor(bot?.color) ? bot.color : 'blue',
    modelId: bot?.model_id ?? null,
    effort: bot?.reasoning_effort ?? null,
    toolkits: bot?.toolkits ?? null,
    connectors: bot?.connectors ?? null,
    mayTrade: bot?.may_trade ?? false,
  }
}

function valuesOf(draft: Draft): BotValues {
  return {
    name: draft.name.trim(),
    description: draft.description.trim() || null,
    instructions: draft.instructions.trim() || null,
    color: draft.color,
    model_id: draft.modelId,
    reasoning_effort: draft.effort,
    toolkits: draft.toolkits,
    connectors: draft.connectors,
    may_trade: draft.mayTrade,
  }
}

interface BotFormProps {
  bot: Bot | null
  onClose: () => void
  onSaved?: (bot: Bot, created: boolean) => void
  onDeleted?: (id: number) => void
}

function BotForm({ bot, onClose, onSaved, onDeleted }: BotFormProps) {
  const queryClient = useQueryClient()
  const ids = {
    name: useId(),
    description: useId(),
    instructions: useId(),
    model: useId(),
    effort: useId(),
    tools: useId(),
    connectors: useId(),
    trade: useId(),
  }
  const [draft, setDraft] = useState<Draft>(() => draftOf(bot))
  const [confirmDelete, setConfirmDelete] = useState(false)
  const set = <K extends keyof Draft>(field: K, value: Draft[K]) =>
    setDraft((current) => ({ ...current, [field]: value }))

  const listing = useQuery({ queryKey: agentQueryKeys.bots(), queryFn: listBots })
  const models = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })
  const connectors = useQuery({ queryKey: mcpQueryKeys.list(), queryFn: getMcpConnectors })

  const enabledModels: AgentModel[] = (models.data ?? []).filter((model) => model.enabled)
  const defaultModel = enabledModels.find((model) => model.is_default)
  const toolkits: BotToolkit[] = listing.data?.toolkits ?? []
  const connectorRows = (connectors.data?.servers ?? []).map((item) => ({
    key: item.key,
    label: item.title || item.key,
  }))

  const save = useMutation({
    mutationFn: () =>
      bot === null ? createBot(valuesOf(draft)) : updateBot(bot.id, valuesOf(draft)),
    onSuccess: (saved) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots() })
      onSaved?.(saved, bot === null)
      onClose()
    },
  })

  const remove = useMutation({
    mutationFn: (id: number) => deleteBot(id),
    onSuccess: (_ack, id) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots() })
      void queryClient.invalidateQueries({ queryKey: [...agentQueryKeys.all, 'conversations'] })
      setConfirmDelete(false)
      onDeleted?.(id)
      onClose()
    },
  })

  const name = draft.name.trim() || 'New bot'
  const error = save.error ?? remove.error
  const busy = save.isPending || remove.isPending

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(event) => {
        event.preventDefault()
        if (draft.name.trim()) save.mutate()
      }}
    >
      <SheetHeader className="flex-row items-center gap-3 border-b border-border px-5 py-4">
        <BotAvatar name={name} color={draft.color} />
        <div className="min-w-0">
          <SheetTitle className="truncate">{bot === null ? 'New bot' : bot.name}</SheetTitle>
          <SheetDescription className="text-xs">
            Its own instructions, model and tools. It can only narrow what a chat gets.
          </SheetDescription>
        </div>
      </SheetHeader>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        <div className="space-y-1.5">
          <Label htmlFor={ids.name}>Name</Label>
          <Input
            id={ids.name}
            value={draft.name}
            maxLength={BOT_LIMITS.name}
            onChange={(event) => set('name', event.target.value)}
            placeholder="Options desk"
            required
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor={ids.description}>Description</Label>
          <Input
            id={ids.description}
            value={draft.description}
            maxLength={BOT_LIMITS.description}
            onChange={(event) => set('description', event.target.value)}
            placeholder="What you use it for"
          />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-baseline justify-between">
            <Label htmlFor={ids.instructions}>Instructions</Label>
            <span className="text-[11px] text-muted-foreground tabular-nums">
              {draft.instructions.length} / {BOT_LIMITS.instructions}
            </span>
          </div>
          <Textarea
            id={ids.instructions}
            value={draft.instructions}
            maxLength={BOT_LIMITS.instructions}
            onChange={(event) => set('instructions', event.target.value)}
            rows={6}
            placeholder="Answer only about NIFTY and BANKNIFTY options. Keep answers short."
          />
          <p className="text-[11px] text-muted-foreground">
            Added to the agent&apos;s own rules, which always stay in force.
          </p>
        </div>

        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">Colour</legend>
          <div className="flex gap-2">
            {(Object.keys(BOT_COLORS) as BotColor[]).map((color) => (
              <button
                key={color}
                type="button"
                onClick={() => set('color', color)}
                aria-label={color}
                aria-pressed={draft.color === color}
                className={cn(
                  'rounded-full p-0.5 ring-offset-background focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                  draft.color === color && 'ring-2 ring-primary'
                )}
              >
                <BotAvatar name={name} color={color} size="sm" />
              </button>
            ))}
          </div>
        </fieldset>

        <div className="grid grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <Label htmlFor={ids.model}>Model</Label>
            <Select
              value={draft.modelId === null ? DEFAULT_MODEL : String(draft.modelId)}
              onValueChange={(next) => set('modelId', next === DEFAULT_MODEL ? null : Number(next))}
            >
              <SelectTrigger id={ids.model} className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={DEFAULT_MODEL}>
                  Default
                  {defaultModel ? ` (${defaultModel.display_name || defaultModel.model_name})` : ''}
                </SelectItem>
                {enabledModels.map((model) => (
                  <SelectItem key={model.id} value={String(model.id)}>
                    {model.display_name || model.model_name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={ids.effort}>Reasoning</Label>
            <Select
              value={draft.effort ?? MODEL_OWN_EFFORT}
              onValueChange={(next) =>
                set('effort', next === MODEL_OWN_EFFORT ? null : (next as ReasoningEffort))
              }
            >
              <SelectTrigger id={ids.effort} className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={MODEL_OWN_EFFORT}>The model&apos;s own</SelectItem>
                {EFFORTS.map((item) => (
                  <SelectItem key={item.value} value={item.value}>
                    {item.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <ChoiceList
          id={ids.tools}
          label="Tools"
          allLabel="All tools"
          chosenLabel="Chosen tools"
          value={draft.toolkits}
          onChange={(next) => set('toolkits', next)}
          options={toolkits.map((item) => ({ key: item.key, label: item.description }))}
        />

        {connectorRows.length > 0 && (
          <ChoiceList
            id={ids.connectors}
            label="Connectors"
            allLabel="All connectors"
            chosenLabel="Chosen connectors"
            value={draft.connectors}
            onChange={(next) => set('connectors', next)}
            options={connectorRows}
          />
        )}

        <div className="flex items-start justify-between gap-4">
          <div className="space-y-0.5">
            <Label htmlFor={ids.trade}>May place orders</Label>
            <p className="text-[11px] leading-relaxed text-muted-foreground">
              Only while trading is also on in Agent settings and in the chat. Every order still
              asks for your approval.
            </p>
          </div>
          <Switch
            id={ids.trade}
            checked={draft.mayTrade}
            onCheckedChange={(checked) => set('mayTrade', checked)}
          />
        </div>

        {error && (
          <p className="flex items-start gap-1.5 text-sm leading-relaxed text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>{agentErrorMessage(error, 'Could not save the bot')}</span>
          </p>
        )}
      </div>

      <SheetFooter className="flex-row items-center justify-end gap-2 border-t border-border px-5 py-3">
        {bot !== null && (
          <Button
            type="button"
            variant="ghost"
            className="mr-auto text-destructive hover:text-destructive"
            onClick={() => setConfirmDelete(true)}
            disabled={busy}
          >
            Delete
          </Button>
        )}
        <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !draft.name.trim()}>
          {save.isPending ? 'Saving' : bot === null ? 'Create bot' : 'Save'}
        </Button>
      </SheetFooter>

      <AlertDialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {bot?.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              Its chats stay, under {listing.data?.builtin.name ?? 'the built-in bot'}.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={(event) => {
                event.preventDefault()
                if (bot) remove.mutate(bot.id)
              }}
              disabled={remove.isPending}
            >
              {remove.isPending ? 'Deleting' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </form>
  )
}

interface ChoiceListProps {
  id: string
  label: string
  allLabel: string
  chosenLabel: string
  /** Null for every one. */
  value: string[] | null
  onChange: (value: string[] | null) => void
  options: Array<{ key: string; label: string }>
}

/** "All", or a chosen list of checkboxes. Switching to chosen starts with everything ticked. */
function ChoiceList({
  id,
  label,
  allLabel,
  chosenLabel,
  value,
  onChange,
  options,
}: ChoiceListProps) {
  const chosen = new Set(value ?? [])
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <Label htmlFor={id}>{label}</Label>
        <Select
          value={value === null ? ALL : CHOSEN}
          onValueChange={(next) => onChange(next === ALL ? null : options.map((item) => item.key))}
        >
          <SelectTrigger id={id} size="sm" className="w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{allLabel}</SelectItem>
            <SelectItem value={CHOSEN}>{chosenLabel}</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {value !== null && (
        <ul className="space-y-1.5 rounded-lg border border-border p-3">
          {options.map((item) => {
            const boxId = `${id}-${item.key}`
            return (
              <li key={item.key} className="flex items-start gap-2">
                <Checkbox
                  id={boxId}
                  checked={chosen.has(item.key)}
                  onCheckedChange={(checked) =>
                    onChange(
                      checked === true
                        ? [...chosen, item.key]
                        : [...chosen].filter((key) => key !== item.key)
                    )
                  }
                  className="mt-0.5"
                />
                <Label htmlFor={boxId} className="text-xs leading-relaxed font-normal">
                  {item.label}
                </Label>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

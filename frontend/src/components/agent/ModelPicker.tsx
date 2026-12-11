/**
 * The model and reasoning control for a conversation or a bot.
 *
 * One pill reading the model's name and, for a model that thinks, its
 * reasoning. It opens one menu: "Use {bot}'s model" when a bot is followed,
 * or "Use the default model" when a bot's own model is picked, a rail of providers (sign-ins, API keys, this computer), the chosen provider's
 * models with four suggested and the rest behind "Show all", the reasoning
 * level, and a way to the model settings.
 *
 * It offers every **enabled** model, the same set the backend accepts. A
 * change applies to the **next** turn. Leaving it alone sends no `model_id`,
 * so the default row is marked rather than assumed. `Auto` effort sends no
 * override, leaving the model row's own effort in force.
 *
 * Each engine is a provider of its own. A conversation takes one engine, or API
 * models, for its whole life, so a row the open conversation would refuse
 * stays listed but disabled, with the chat route's own sentence as its tooltip.
 *
 * No vendor logo is drawn: a provider shows the kind of provider it is.
 */

import * as DropdownMenuPrimitive from '@radix-ui/react-dropdown-menu'
import { useQuery } from '@tanstack/react-query'
import {
  BadgeCheck,
  Check,
  ChevronDown,
  ChevronUp,
  Cpu,
  KeyRound,
  type LucideIcon,
  Plug,
  Route,
  Search,
  Server,
  SlidersHorizontal,
  Sparkle,
  Sparkles,
  SquareTerminal,
} from 'lucide-react'
import { Fragment, type KeyboardEvent, useId, useMemo, useState } from 'react'
import { type AgentModel, agentQueryKeys, listModels, type ReasoningEffort } from '@/api/agent'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  type ConversationPin,
  type EngineReadiness,
  type EngineTitles,
  engineKindOf,
  isEngineModel,
  pinRefusal,
  turnRefusal,
  useEngineReadiness,
  useEngineTitles,
} from '@/lib/agent/engines'
import {
  type ModelProvider,
  modelProviders,
  providerOf,
  RAIL_SECTIONS,
} from '@/lib/agent/modelProviders'
import { REASONING_CHOICES, reasoningLabel } from '@/lib/agent/reasoning'
import { isSubscriptionModel } from '@/lib/agent/subscription'
import { cn } from '@/lib/utils'

/** Above this many models a provider grows a search box. */
const SEARCH_THRESHOLD = 6
/** Models a provider suggests before "Show all". */
const SUGGESTED = 4

const MENU_ROW =
  'group/row relative flex h-[30px] w-full min-w-0 shrink-0 cursor-default items-center gap-2 rounded-md px-2 text-left text-[13px] leading-[18px] outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[disabled]:pointer-events-auto data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50'
const CAPS = 'text-[10.5px] leading-[14px] font-medium tracking-[0.06em] uppercase'
const DIVIDER = 'border-foreground/[0.08]'

function modelLabel(model: AgentModel | null | undefined): string {
  return model?.display_name || model?.model_name || ''
}

const KIND_MARKS: Record<string, LucideIcon> = {
  anthropic: Sparkle,
  openai: Sparkles,
  openai_compatible: Plug,
  ollama: Cpu,
}

function providerMark(provider: Pick<ModelProvider, 'key' | 'section'>): LucideIcon {
  const [family, kind = ''] = provider.key.split(':')
  if (family === 'engine') return SquareTerminal
  if (family === 'plan') return BadgeCheck
  if (family === 'litellm') return Route
  if (provider.section === 'local' && kind !== 'ollama') return Server
  return KIND_MARKS[kind] ?? Sparkles
}

interface ProviderStatus {
  label: string
  ready: boolean
  /** Why no model of the provider can answer now, in the chat route's sentence. */
  reason: string | null
}

function providerStatus(provider: ModelProvider, readiness: EngineReadiness): ProviderStatus {
  const engine = provider.key.startsWith('engine:')
  const refusals = provider.models.map((model) => turnRefusal(model, readiness))
  if (refusals.every((refusal) => refusal !== null)) {
    return {
      label: engine ? 'Not ready' : 'Unavailable',
      ready: false,
      reason: refusals[0] ?? null,
    }
  }
  const version = engine
    ? readiness?.engines.get(engineKindOf(provider.models[0]) ?? '')?.version
    : null
  return { label: version ? `${version} (${provider.title})` : 'Ready', ready: true, reason: null }
}

/** The bot whose model a chat follows while the picker's value is null. */
export interface FollowBot {
  botName: string
  /**
   * The model the chat follows: the bot's own, else, while no model is the
   * default, the one last picked; null for the configured default.
   */
  modelId: number | null
}

/** The radio value of the follow row; no model id is ever this. */
const FOLLOW = 'follow'

export interface ModelPickerProps {
  /** The chosen model, or null to run on the configured default (or on `follow`'s). */
  value: number | null
  onChange: (modelId: number | null) => void
  /**
   * Reasoning effort for the NEXT message. `off` sends no override, leaving
   * the model row's own default in force.
   */
  effort?: ReasoningEffort
  onEffortChange?: (effort: ReasoningEffort) => void
  disabled?: boolean
  /** Leave engine rows out, on a surface engines do not answer on. */
  hideEngines?: boolean
  /** What the open conversation can still take; null or absent takes any model. */
  pin?: ConversationPin
  /** Offer the bot's own model as the first row, and read null as it. */
  follow?: FollowBot
  /** Opens the model settings from the menu's last row; absent leaves the row out. */
  onManage?: () => void
  /** What a pick sets: this chat's model or the bot's. */
  scope?: 'chat' | 'bot'
  /** `pill` floats over the composer; `row` sits flat at the end of a settings row. */
  variant?: 'pill' | 'row'
  className?: string
}

interface RailProps {
  providers: ModelProvider[]
  current: string
  statuses: ReadonlyMap<string, ProviderStatus>
  onSelect: (key: string) => void
}

function ProviderRail({ providers, current, statuses, onSelect }: RailProps) {
  const sections = RAIL_SECTIONS.map((entry) => ({
    ...entry,
    providers: providers.filter((provider) => provider.section === entry.section),
  })).filter((entry) => entry.providers.length > 0)
  return (
    <DropdownMenuPrimitive.RadioGroup
      aria-label="Providers"
      value={current}
      onValueChange={onSelect}
      className={cn(
        'flex w-14 shrink-0 flex-col items-center gap-1 overflow-y-auto border-e p-2',
        DIVIDER
      )}
    >
      {sections.map((entry, index) => (
        <Fragment key={entry.section}>
          <div
            className={cn(
              CAPS,
              '-mx-2 w-14 pb-0.5 text-center text-[9.5px] whitespace-nowrap text-muted-foreground',
              index > 0 ? 'pt-2' : 'pt-0.5'
            )}
          >
            {entry.title}
          </div>
          {entry.providers.map((provider) => {
            const Mark = providerMark(provider)
            const status = statuses.get(provider.key)
            return (
              <DropdownMenuPrimitive.RadioItem
                key={provider.key}
                value={provider.key}
                aria-label={provider.title}
                title={status ? `${provider.title} · ${status.label}` : provider.title}
                onSelect={(event) => event.preventDefault()}
                className="relative flex size-9 shrink-0 cursor-default items-center justify-center rounded-[8px] text-muted-foreground outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[state=checked]:bg-foreground/[0.08] data-[state=checked]:text-foreground"
              >
                <Mark size={18} aria-hidden />
                {provider.section === 'api' ? (
                  <span className="absolute bottom-0 left-0 flex size-3.5 items-center justify-center rounded-full bg-popover text-muted-foreground">
                    <KeyRound size={9} aria-hidden />
                  </span>
                ) : null}
                {status && !status.ready ? (
                  <span className="absolute right-0.5 bottom-0.5 size-1.5 rounded-full bg-amber-500 ring-2 ring-popover" />
                ) : null}
              </DropdownMenuPrimitive.RadioItem>
            )
          })}
        </Fragment>
      ))}
    </DropdownMenuPrimitive.RadioGroup>
  )
}

interface RowContext {
  pin: ConversationPin
  titles: EngineTitles
  readiness: EngineReadiness
  /** The model a following chat runs on, tagged as the bot's. */
  botModelId: number | null
}

function ModelRow({ model, context }: { model: AgentModel; context: RowContext }) {
  const refusal =
    pinRefusal(model, context.pin, context.titles) ?? turnRefusal(model, context.readiness)
  return (
    <DropdownMenuPrimitive.RadioItem
      value={String(model.id)}
      disabled={refusal !== null}
      title={refusal ?? undefined}
      className={cn(MENU_ROW, 'data-[state=checked]:bg-foreground/[0.06]')}
    >
      <span className="min-w-0 truncate">{modelLabel(model)}</span>
      {model.is_default ? (
        <span className="shrink-0 rounded-[4px] bg-foreground/[0.08] px-1.5 text-[11px] leading-[18px] text-muted-foreground">
          Default
        </span>
      ) : null}
      {model.id === context.botModelId ? (
        <span className="shrink-0 text-[12px] leading-4 text-muted-foreground">(bot's model)</span>
      ) : null}
      <DropdownMenuPrimitive.ItemIndicator className="icon-swap-in ms-auto flex shrink-0 text-primary">
        <Check size={14} aria-hidden />
      </DropdownMenuPrimitive.ItemIndicator>
    </DropdownMenuPrimitive.RadioItem>
  )
}

function SearchField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      const list = event.currentTarget.closest('[data-provider-pane]')
      list?.querySelector<HTMLElement>('[role="menuitemradio"]:not([data-disabled])')?.focus()
      return
    }
    if (event.key !== 'Escape') event.stopPropagation()
  }
  return (
    <div
      className={cn('group/search flex h-9 shrink-0 items-center gap-2 border-b px-3.5', DIVIDER)}
    >
      <Search
        size={16}
        className="shrink-0 text-muted-foreground group-focus-within/search:text-foreground"
        aria-hidden
      />
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder="Search models"
        aria-label="Search models"
        className="min-w-0 flex-1 bg-transparent text-[13px] leading-[18px] outline-none placeholder:text-muted-foreground"
      />
    </div>
  )
}

interface PaneProps {
  provider: ModelProvider
  status: ProviderStatus
  hint: string
  context: RowContext
  currentId: number | null
  expanded: boolean
  onToggle: () => void
}

interface PaneListing {
  /** The rows the pane shows. */
  shown: AgentModel[]
  /** The caption above them. */
  label: string
  /** True when the provider has more models than it suggests and no search is typed. */
  folds: boolean
  /** True when a search is typed and no model matches it. */
  nothingMatches: boolean
}

function paneListing(
  models: AgentModel[],
  needle: string,
  expanded: boolean,
  currentId: number | null
): PaneListing {
  if (needle) {
    const matching = models.filter((model) =>
      `${model.display_name} ${model.model_name}`.toLowerCase().includes(needle)
    )
    return {
      shown: matching,
      label: `${matching.length} ${matching.length === 1 ? 'result' : 'results'}`,
      folds: false,
      nothingMatches: matching.length === 0,
    }
  }
  if (models.length <= SUGGESTED) {
    return { shown: models, label: 'Suggested', folds: false, nothingMatches: false }
  }
  if (expanded) {
    return {
      shown: models,
      label: `All models · ${models.length}`,
      folds: true,
      nothingMatches: false,
    }
  }
  return {
    shown: models.filter((model, index) => index < SUGGESTED || model.id === currentId),
    label: 'Suggested',
    folds: true,
    nothingMatches: false,
  }
}

function ProviderHeading({
  title,
  status,
  hint,
}: {
  title: string
  status: ProviderStatus
  hint: string
}) {
  return (
    <div className="shrink-0 px-3.5 pt-3 pb-2">
      <div className="flex items-center justify-between gap-3">
        <div className="truncate text-[14px] leading-5 font-semibold">{title}</div>
        <span
          className={cn(
            'max-w-[55%] shrink-0 truncate rounded-md px-1.5 py-px text-[11px] leading-4',
            status.ready
              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
              : 'bg-amber-500/10 text-amber-700 dark:text-amber-400'
          )}
        >
          {status.label}
        </span>
      </div>
      <p className="mt-0.5 text-[12px] leading-4 text-muted-foreground">{status.reason ?? hint}</p>
    </div>
  )
}

function FoldRow({
  expanded,
  count,
  onToggle,
}: {
  expanded: boolean
  count: number
  onToggle: () => void
}) {
  const Chevron = expanded ? ChevronUp : ChevronDown
  return (
    <DropdownMenuPrimitive.Item
      onSelect={(event) => {
        event.preventDefault()
        onToggle()
      }}
      className={cn(MENU_ROW, 'text-muted-foreground data-[highlighted]:text-foreground')}
    >
      <span className="min-w-0 flex-1 truncate">
        {expanded ? 'Show suggested only' : `Show all ${count} models`}
      </span>
      <Chevron size={16} className="shrink-0" aria-hidden />
    </DropdownMenuPrimitive.Item>
  )
}

function ProviderPane({
  provider,
  status,
  hint,
  context,
  currentId,
  expanded,
  onToggle,
}: PaneProps) {
  const [query, setQuery] = useState('')
  const labelId = useId()
  const listing = paneListing(provider.models, query.trim().toLowerCase(), expanded, currentId)
  return (
    <div data-provider-pane className="flex min-h-0 min-w-0 flex-1 flex-col">
      <ProviderHeading title={provider.title} status={status} hint={hint} />
      {provider.models.length > SEARCH_THRESHOLD ? (
        <SearchField value={query} onChange={setQuery} />
      ) : null}
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto p-1.5">
        <div
          id={labelId}
          className={cn(CAPS, 'flex h-6 shrink-0 items-end px-2 pb-1 text-muted-foreground')}
        >
          {listing.label}
        </div>
        <DropdownMenuPrimitive.Group aria-labelledby={labelId} className="flex flex-col gap-0.5">
          {listing.shown.map((model) => (
            <ModelRow key={model.id} model={model} context={context} />
          ))}
        </DropdownMenuPrimitive.Group>
        {listing.nothingMatches ? (
          <p className="px-2 py-5 text-center text-[13px] leading-[18px] text-muted-foreground">
            Nothing matches “{query.trim()}”
          </p>
        ) : null}
        {listing.folds ? (
          <FoldRow expanded={expanded} count={provider.models.length} onToggle={onToggle} />
        ) : null}
      </div>
    </div>
  )
}

interface EffortProps {
  effort: ReasoningEffort
  onEffortChange: (effort: ReasoningEffort) => void
  canReason: boolean
  modelName: string
}

function EffortRow({ effort, onEffortChange, canReason, modelName }: EffortProps) {
  const labelId = useId()
  return (
    <div
      className={cn(
        'flex h-10 shrink-0 items-center justify-between gap-3 border-t px-3.5',
        DIVIDER
      )}
    >
      <span id={labelId} className="text-[13px] leading-[18px]">
        Reasoning
      </span>
      {canReason ? (
        <DropdownMenuPrimitive.RadioGroup
          aria-labelledby={labelId}
          value={effort}
          onValueChange={(next) => onEffortChange(next as ReasoningEffort)}
          className="grid grid-cols-4 gap-0.5 rounded-full bg-foreground/[0.05] p-[3px]"
        >
          {REASONING_CHOICES.map((item) => (
            <DropdownMenuPrimitive.RadioItem
              key={item.value}
              value={item.value}
              title={item.hint}
              onSelect={(event) => event.preventDefault()}
              className="flex h-6 min-w-[52px] cursor-default items-center justify-center rounded-full px-2 text-[12px] text-muted-foreground outline-none select-none data-[highlighted]:text-foreground data-[state=checked]:bg-background data-[state=checked]:font-medium data-[state=checked]:text-foreground data-[state=checked]:shadow-[0_1px_2px_rgb(0_0_0/0.08)]"
            >
              {item.label}
            </DropdownMenuPrimitive.RadioItem>
          ))}
        </DropdownMenuPrimitive.RadioGroup>
      ) : (
        <span
          className="truncate text-[12px] leading-4 text-muted-foreground"
          title={`${modelName} does not take a reasoning effort. Pick a reasoning model to control how hard it thinks.`}
        >
          Not offered by {modelName}
        </span>
      )}
    </div>
  )
}

function Placeholder({ text, className }: { text: string; className?: string }) {
  return (
    <div
      className={cn(
        'flex h-8 items-center rounded-full px-3 text-[13px] text-muted-foreground',
        className
      )}
    >
      {text}
    </div>
  )
}

interface Selection {
  /** The model the pill names: the pick, else the bot's, else the default. */
  selected: AgentModel | null
  selectedId: number | null
  /** The model a following chat runs on; null when nothing is followed. */
  followModel: AgentModel | null
  /** The radio value checked in the menu. */
  checked: string
  /** The bot's model, tagged in its row; null when nothing is followed. */
  botModelId: number | null
}

function selectionOf(
  models: AgentModel[],
  value: number | null,
  follow: FollowBot | undefined,
  followsDefault: boolean
): Selection {
  const defaultModel = models.find((model) => model.is_default) ?? null
  const fallbackId = follow?.modelId ?? defaultModel?.id ?? null
  const selectedId = value ?? fallbackId
  const selected = models.find((model) => model.id === selectedId) ?? defaultModel
  if (!follow && !followsDefault) {
    return {
      selected,
      selectedId,
      followModel: null,
      checked: selectedId === null ? '' : String(selectedId),
      botModelId: null,
    }
  }
  return {
    selected,
    selectedId,
    followModel: models.find((model) => model.id === fallbackId) ?? null,
    checked: value === null ? FOLLOW : String(selectedId),
    botModelId: follow ? fallbackId : null,
  }
}

function triggerTitle(
  refusal: string | null,
  onPlan: boolean,
  follow: FollowBot | undefined,
  followsDefault: boolean,
  value: number | null
): string | undefined {
  if (refusal) return refusal
  if (onPlan)
    return 'The next turn runs on your ChatGPT Plus or Pro plan rather than on API credits.'
  if (follow) return value === null ? `Uses ${follow.botName}'s model` : "This chat's own model"
  if (followsDefault) {
    return value === null ? DEFAULT_MODEL_TITLE : "This bot's own model, whatever the default is"
  }
  return undefined
}

const DEFAULT_MODEL_TITLE = 'Follows the default model set in Agent settings'

interface TriggerProps {
  label: string
  /** Shown after the label: the model is the default the bot follows. */
  followsDefault: boolean
  onPlan: boolean
  effort: ReasoningEffort
  showEffort: boolean
  mark: LucideIcon
  title: string | undefined
  disabled: boolean
  variant: 'pill' | 'row'
  className?: string
}

function PickerTrigger({
  label,
  followsDefault,
  onPlan,
  effort,
  showEffort,
  mark: Mark,
  title,
  disabled,
  variant,
  className,
}: TriggerProps) {
  return (
    <DropdownMenuTrigger
      disabled={disabled}
      className={cn(
        'group flex min-w-0 shrink-0 items-center rounded-full text-[13px] leading-[18px] text-muted-foreground transition-colors outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring aria-expanded:text-foreground disabled:cursor-not-allowed disabled:opacity-60',
        TRIGGER[variant],
        className
      )}
      aria-label={
        onPlan
          ? `Model ${label}, on your ChatGPT plan, reasoning ${reasoningLabel(effort)}. Change either.`
          : `Model ${label}, reasoning ${reasoningLabel(effort)}. Change either.`
      }
      title={title}
    >
      <span className="me-1.5 flex shrink-0" aria-hidden>
        <Mark size={14} />
      </span>
      <span className="max-w-[160px] min-w-0 truncate">{label}</span>
      {followsDefault ? <span className="ms-1 shrink-0 opacity-80">(default)</span> : null}
      {onPlan ? <span className="ms-1 shrink-0 opacity-80">on plan</span> : null}
      {showEffort ? (
        <span className="ms-1.5 shrink-0 opacity-80">{reasoningLabel(effort)}</span>
      ) : null}
      <ChevronDown
        size={12}
        strokeWidth={2}
        aria-hidden
        className="chevron-turn ms-1 shrink-0 opacity-60 group-aria-expanded:rotate-180"
      />
    </DropdownMenuTrigger>
  )
}

interface FollowRowProps {
  label: string
  followModel: AgentModel | null
  refusal: string | null
  checked: string
  onPick: (next: string) => void
}

function FollowRow({ label, followModel, refusal, checked, onPick }: FollowRowProps) {
  return (
    <DropdownMenuPrimitive.RadioGroup value={checked} onValueChange={onPick}>
      <DropdownMenuPrimitive.RadioItem
        value={FOLLOW}
        disabled={refusal !== null}
        title={refusal ?? undefined}
        className={cn(
          'flex h-9 w-full shrink-0 cursor-default items-center justify-between gap-2 border-b px-3.5 text-[13px] leading-[18px] outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[disabled]:pointer-events-auto data-[disabled]:opacity-50',
          DIVIDER
        )}
      >
        <span className="flex min-w-0 items-baseline gap-2">
          <span className="shrink-0 font-medium">{label}</span>
          {followModel ? (
            <span className="truncate text-[12px] leading-4 text-muted-foreground">
              {modelLabel(followModel)}
            </span>
          ) : null}
        </span>
        <DropdownMenuPrimitive.ItemIndicator className="icon-swap-in flex shrink-0 text-primary">
          <Check size={14} aria-hidden />
        </DropdownMenuPrimitive.ItemIndicator>
      </DropdownMenuPrimitive.RadioItem>
    </DropdownMenuPrimitive.RadioGroup>
  )
}

function ManageRow({ onManage }: { onManage: () => void }) {
  return (
    <div className={cn('flex h-9 shrink-0 items-center border-t px-1.5', DIVIDER)}>
      <DropdownMenuPrimitive.Item
        onSelect={onManage}
        className="flex h-7 cursor-default items-center gap-1.5 rounded-md px-2 text-[12px] leading-4 text-muted-foreground outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[highlighted]:text-foreground"
      >
        <SlidersHorizontal size={14} aria-hidden />
        Manage models
      </DropdownMenuPrimitive.Item>
    </div>
  )
}

const TRIGGER: Record<'pill' | 'row', string> = {
  pill: 'h-8 bg-card px-2.5 shadow-[0_1px_2px_rgb(0_0_0/0.06)] ring-1 ring-inset ring-foreground/[0.07] hover:bg-muted/60 aria-expanded:ring-2 aria-expanded:ring-ring',
  row: 'h-7 px-1.5 hover:bg-foreground/[0.06] aria-expanded:bg-foreground/[0.08]',
}

export function ModelPicker({
  value,
  onChange,
  effort = 'off',
  onEffortChange,
  disabled = false,
  hideEngines = false,
  pin = null,
  follow,
  onManage,
  scope = 'chat',
  variant = 'pill',
  className,
}: ModelPickerProps) {
  const [railKey, setRailKey] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())

  const { data, isLoading } = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })

  const models: AgentModel[] = useMemo(
    () => (data ?? []).filter((model) => model.enabled && !(hideEngines && isEngineModel(model))),
    [data, hideEngines]
  )
  const hasEngineRows = models.some(isEngineModel)
  const titles = useEngineTitles(hasEngineRows)
  const readiness = useEngineReadiness(hasEngineRows)
  const providers = useMemo(() => modelProviders(models, titles), [models, titles])
  const statuses = useMemo(
    () => new Map(providers.map((provider) => [provider.key, providerStatus(provider, readiness)])),
    [providers, readiness]
  )

  if (isLoading) return <Placeholder text="Loading models" className={className} />
  if (models.length === 0) return <Placeholder text="No enabled model" className={className} />

  const followsDefault = scope === 'bot' && !follow
  const { selected, selectedId, followModel, checked, botModelId } = selectionOf(
    models,
    value,
    follow,
    followsDefault
  )
  const selectedLabel = modelLabel(selected) || 'Select a model'
  const selectedOnPlan = isSubscriptionModel(selected?.model_name)
  const selectedRefusal = pinRefusal(selected, pin, titles) ?? turnRefusal(selected, readiness)
  const canReason = selected?.supports_reasoning ?? false
  const context: RowContext = { pin, titles, readiness, botModelId }

  const selectedProvider = providers.find((provider) =>
    provider.models.some((model) => model.id === selected?.id)
  )
  const provider =
    providers.find((entry) => entry.key === railKey) ?? selectedProvider ?? providers[0]
  const status = statuses.get(provider.key) ?? { label: 'Ready', ready: true, reason: null }
  const hint =
    provider.key === 'plan'
      ? 'On your ChatGPT plan, not API credits.'
      : `Choose a model for this ${scope}.`

  const pick = (next: string) => {
    if (next === FOLLOW) {
      onChange(null)
      return
    }
    const parsed = Number(next)
    onChange(Number.isFinite(parsed) ? parsed : null)
  }

  const toggle = (key: string) =>
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  return (
    <DropdownMenu
      onOpenChange={(open) => {
        if (!open) setRailKey(null)
      }}
    >
      <PickerTrigger
        label={selectedLabel}
        followsDefault={followsDefault && value === null && selected !== null}
        onPlan={selectedOnPlan}
        effort={effort}
        showEffort={Boolean(onEffortChange) && canReason}
        mark={selected ? providerMark(providerOf(selected, titles)) : Sparkles}
        title={triggerTitle(selectedRefusal, selectedOnPlan, follow, followsDefault, value)}
        disabled={disabled}
        variant={variant}
        className={className}
      />

      <DropdownMenuContent
        align="end"
        sideOffset={6}
        aria-label="Choose model"
        className="flex max-h-[min(600px,var(--radix-dropdown-menu-content-available-height))] w-[380px] max-w-[calc(100vw-16px)] flex-col overflow-hidden rounded-xl border-foreground/[0.08] p-0 shadow-lg"
      >
        {follow || followsDefault ? (
          <FollowRow
            label={follow ? `Use ${follow.botName}'s model` : 'Use the default model'}
            followModel={followModel}
            refusal={pinRefusal(followModel, pin, titles)}
            checked={checked}
            onPick={pick}
          />
        ) : null}
        <div className="flex min-h-0 min-w-0 flex-1">
          <ProviderRail
            providers={providers}
            current={provider.key}
            statuses={statuses}
            onSelect={setRailKey}
          />
          <DropdownMenuPrimitive.RadioGroup
            value={checked}
            onValueChange={pick}
            className="flex min-h-0 min-w-0 flex-1"
          >
            <ProviderPane
              key={provider.key}
              provider={provider}
              status={status}
              hint={hint}
              context={context}
              currentId={selectedId}
              expanded={expanded.has(provider.key)}
              onToggle={() => toggle(provider.key)}
            />
          </DropdownMenuPrimitive.RadioGroup>
        </div>
        {onEffortChange ? (
          <EffortRow
            effort={effort}
            onEffortChange={onEffortChange}
            canReason={canReason}
            modelName={selectedLabel}
          />
        ) : null}
        {onManage ? <ManageRow onManage={onManage} /> : null}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

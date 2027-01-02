/**
 * The model and thinking control for a conversation or a bot.
 *
 * One pill reading the model's name and, for a model that thinks, its
 * thinking level. It opens one menu that asks three things: the AI (every
 * connected engine, sign-in, API key and local server), the Model (every model
 * that AI offers, four suggested and the rest behind "Show all", with a search
 * past eight), and Thinking. Browsing an AI changes nothing; only picking a
 * model does.
 *
 * A model the trader never used has no row yet: picking it asks the server to
 * add one, so the value stays a model row id for chats, bots and routines
 * alike. Leaving the menu alone sends no `model_id`, so the default row is
 * marked rather than assumed. `Auto` thinking sends no override, leaving the
 * model row's own effort in force. A change applies to the **next** turn.
 *
 * A conversation takes one engine, or API models, for its whole life, so a
 * model the open conversation would refuse stays listed but disabled, with
 * the chat route's own sentence as its tooltip.
 *
 * No vendor logo is drawn: an AI shows the kind of provider it is.
 */

import * as DropdownMenuPrimitive from '@radix-ui/react-dropdown-menu'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BadgeCheck,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Cpu,
  Lightbulb,
  Loader2,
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
import { Fragment, type KeyboardEvent, useId, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  type AgentModel,
  agentErrorMessage,
  agentQueryKeys,
  listModelCatalog,
  listModels,
  pickCatalogModel,
  type ReasoningEffort,
} from '@/api/agent'
import { sectionPath } from '@/components/agent/config/sections'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  type ConversationPin,
  pinRefusal,
  turnRefusal,
  useEngineReadiness,
  useEngineTitles,
} from '@/lib/agent/engines'
import {
  findRow,
  type MenuAi,
  type MenuModel,
  menuAis,
  modelListing,
  SEARCH_ABOVE,
  SUGGESTED,
} from '@/lib/agent/modelMenu'
import { RAIL_SECTIONS } from '@/lib/agent/modelProviders'
import { REASONING_CHOICES, reasoningLabel } from '@/lib/agent/reasoning'
import { isSubscriptionModel } from '@/lib/agent/subscription'
import { cn } from '@/lib/utils'

const MENU_ROW =
  'group/row relative flex h-8 w-full min-w-0 shrink-0 cursor-default items-center gap-2 rounded-md px-2 text-left text-[13px] leading-[18px] outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[disabled]:pointer-events-auto data-[disabled]:cursor-not-allowed data-[disabled]:opacity-50'
const CAPS = 'text-[10.5px] leading-[14px] font-medium tracking-[0.06em] uppercase'
const DIVIDER = 'border-foreground/[0.08]'
const META = 'max-w-[45%] shrink-0 truncate text-[12px] leading-4 text-muted-foreground'

type Page = 'main' | 'ai' | 'model'

const KIND_MARKS: Record<string, LucideIcon> = {
  anthropic: Sparkle,
  openai: Sparkles,
  openai_compatible: Plug,
  ollama: Cpu,
  command_code: SquareTerminal,
}

function aiMark(ai: Pick<MenuAi, 'key' | 'section'> | null | undefined): LucideIcon {
  if (!ai) return Sparkles
  const [family, kind = ''] = ai.key.split(':')
  if (family === 'engine') return SquareTerminal
  if (family === 'plan') return BadgeCheck
  if (family === 'litellm') return Route
  if (ai.section === 'local' && kind !== 'ollama') return Server
  return KIND_MARKS[kind] ?? Sparkles
}

function modelLabel(model: AgentModel | null | undefined): string {
  return model?.display_name || model?.model_name || ''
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

/** The radio value of the follow row; no model key is ever this. */
const FOLLOW = 'follow'

export interface ModelPickerProps {
  /** The chosen model, or null to run on the configured default (or on `follow`'s). */
  value: number | null
  onChange: (modelId: number | null) => void
  /**
   * Thinking effort for the NEXT message. `off` sends no override, leaving
   * the model row's own default in force.
   */
  effort?: ReasoningEffort
  onEffortChange?: (effort: ReasoningEffort) => void
  disabled?: boolean
  /** Leave engines out, on a surface engines do not answer on. */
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

const TRIGGER: Record<'pill' | 'row', string> = {
  pill: 'h-8 bg-card px-2.5 shadow-[0_1px_2px_rgb(0_0_0/0.06)] ring-1 ring-inset ring-foreground/[0.07] hover:bg-muted/60 aria-expanded:ring-2 aria-expanded:ring-ring',
  row: 'h-7 px-1.5 hover:bg-foreground/[0.06] aria-expanded:bg-foreground/[0.08]',
}

const DEFAULT_MODEL_TITLE = 'Follows the default model set in Agent settings'

interface TriggerProps {
  label: string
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
          ? `Model ${label}, on your ChatGPT plan, thinking ${reasoningLabel(effort)}. Change either.`
          : `Model ${label}, thinking ${reasoningLabel(effort)}. Change either.`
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

/** A row that opens a page: its label, its value, a warning if any, and an arrow. */
function PageRow({
  mark: Mark,
  label,
  value,
  warning,
  onOpen,
}: {
  mark: LucideIcon
  label: string
  value: string
  warning: string | null
  onOpen: () => void
}) {
  return (
    <DropdownMenuPrimitive.Item
      onSelect={(event) => {
        event.preventDefault()
        onOpen()
      }}
      onKeyDown={(event) => {
        if (event.key === 'ArrowRight') {
          event.preventDefault()
          onOpen()
        }
      }}
      aria-label={`${label}: ${value}${warning ? `, ${warning}` : ''}`}
      title={warning ?? undefined}
      className={MENU_ROW}
    >
      <Mark size={16} className="shrink-0 text-muted-foreground" aria-hidden />
      <span className="w-14 shrink-0 text-muted-foreground">{label}</span>
      <span className="min-w-0 flex-1 truncate font-medium">{value}</span>
      {warning ? <span className={cn(META, 'text-warning')}>Not ready</span> : null}
      <ChevronRight size={16} className="shrink-0 text-muted-foreground" aria-hidden />
    </DropdownMenuPrimitive.Item>
  )
}

function PageHead({ title, onBack }: { title: string; onBack: () => void }) {
  return (
    <div className="flex h-10 shrink-0 items-center gap-1 px-1.5">
      <DropdownMenuPrimitive.Item
        onSelect={(event) => {
          event.preventDefault()
          onBack()
        }}
        onKeyDown={(event) => {
          if (event.key === 'ArrowLeft') {
            event.preventDefault()
            onBack()
          }
        }}
        className="flex h-7 shrink-0 cursor-default items-center gap-0.5 rounded-full ps-1 pe-2 text-[13px] leading-[18px] text-muted-foreground outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[highlighted]:text-foreground"
      >
        <ChevronLeft size={16} aria-hidden />
        Back
      </DropdownMenuPrimitive.Item>
      <span className="min-w-0 truncate text-[13px] leading-[18px] font-semibold">{title}</span>
    </div>
  )
}

interface FollowRowProps {
  label: string
  followModel: AgentModel | null
  refusal: string | null
  checked: boolean
  onPick: () => void
}

function FollowRow({ label, followModel, refusal, checked, onPick }: FollowRowProps) {
  return (
    <DropdownMenuPrimitive.RadioGroup value={checked ? FOLLOW : ''} onValueChange={onPick}>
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

interface ThinkingProps {
  effort: ReasoningEffort
  onEffortChange: (effort: ReasoningEffort) => void
  canReason: boolean
  modelName: string
}

function Thinking({ effort, onEffortChange, canReason, modelName }: ThinkingProps) {
  const labelId = useId()
  return (
    <div className={cn('flex shrink-0 flex-col gap-1 border-t px-3.5 py-2', DIVIDER)}>
      <span id={labelId} className="flex items-center gap-2 text-[13px] leading-[18px]">
        <Lightbulb size={16} className="text-muted-foreground" aria-hidden />
        Thinking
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
              className="flex h-7 cursor-default items-center justify-center rounded-full px-2 text-[12px] text-muted-foreground outline-none select-none data-[highlighted]:text-foreground data-[state=checked]:bg-background data-[state=checked]:font-medium data-[state=checked]:text-foreground data-[state=checked]:shadow-[0_1px_2px_rgb(0_0_0/0.08)]"
            >
              {item.label}
            </DropdownMenuPrimitive.RadioItem>
          ))}
        </DropdownMenuPrimitive.RadioGroup>
      ) : (
        <span
          className="truncate text-[12px] leading-4 text-muted-foreground"
          title={`${modelName} does not take a thinking level. Pick a model that thinks to control how hard it thinks.`}
        >
          Not offered by {modelName}
        </span>
      )}
    </div>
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

function AiPage({
  ais,
  currentKey,
  onBrowse,
  onBack,
}: {
  ais: MenuAi[]
  currentKey: string | null
  onBrowse: (key: string) => void
  onBack: () => void
}) {
  const describedBy = useId()
  const sections = RAIL_SECTIONS.map((entry) => ({
    ...entry,
    ais: ais.filter((ai) => ai.section === entry.section),
  })).filter((entry) => entry.ais.length > 0)
  return (
    <>
      <PageHead title="AI" onBack={onBack} />
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-1.5 pb-1.5">
        {sections.map((entry) => (
          <DropdownMenuPrimitive.Group
            key={entry.section}
            aria-label={entry.title}
            className="flex flex-col gap-0.5"
          >
            <div
              className={cn(CAPS, 'flex h-6 shrink-0 items-end px-2 pb-1 text-muted-foreground')}
            >
              {entry.title}
            </div>
            {entry.ais.map((ai) => {
              const Mark = aiMark(ai)
              const count = ai.models.length
              const description = `${describedBy}-${ai.key}`
              return (
                <DropdownMenuPrimitive.Item
                  key={ai.key}
                  data-model-ai={ai.key}
                  aria-label={ai.refusal ? `${ai.title}, not ready` : ai.title}
                  aria-describedby={description}
                  title={ai.refusal ?? undefined}
                  onSelect={(event) => {
                    event.preventDefault()
                    onBrowse(ai.key)
                  }}
                  className={MENU_ROW}
                >
                  <Mark size={16} className="shrink-0 text-muted-foreground" aria-hidden />
                  <span className="min-w-0 flex-1 truncate">{ai.title}</span>
                  {ai.refusal ? <span className={cn(META, 'text-warning')}>Not ready</span> : null}
                  <span className={META} aria-hidden>
                    {count}
                  </span>
                  <span id={description} className="sr-only">
                    {`${count} ${count === 1 ? 'model' : 'models'}${ai.key === currentKey ? ', in use' : ''}`}
                  </span>
                  {ai.key === currentKey ? (
                    <Check size={14} className="shrink-0 text-primary" aria-hidden />
                  ) : (
                    <ChevronRight
                      size={16}
                      className="shrink-0 text-muted-foreground"
                      aria-hidden
                    />
                  )}
                </DropdownMenuPrimitive.Item>
              )
            })}
          </DropdownMenuPrimitive.Group>
        ))}
      </div>
    </>
  )
}

function SearchField({
  value,
  onChange,
  placeholder,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
}) {
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      const list = event.currentTarget.closest('[data-model-page]')
      list?.querySelector<HTMLElement>('[role="menuitemradio"]:not([data-disabled])')?.focus()
      return
    }
    if (event.key !== 'Escape') event.stopPropagation()
  }
  return (
    <div
      className={cn('group/search flex h-9 shrink-0 items-center gap-2 border-y px-3.5', DIVIDER)}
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
        placeholder={placeholder}
        aria-label="Search models"
        className="min-w-0 flex-1 bg-transparent text-[13px] leading-[18px] outline-none placeholder:text-muted-foreground"
      />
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
  const row = (
    <DropdownMenuPrimitive.Item
      aria-expanded={expanded}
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
  if (!expanded) return row
  return (
    <div className="sticky -bottom-1.5 z-[1] -mx-1.5 -mb-1.5 bg-gradient-to-b from-transparent to-popover to-[12px] px-1.5 pt-3 pb-1.5">
      {row}
    </div>
  )
}

interface ModelPageProps {
  ai: MenuAi
  currentKey: string | null
  botRowId: number | null
  pending: string | null
  failure: string | null
  onPick: (model: MenuModel) => void
  onBack: () => void
}

function ModelRowItem({
  model,
  pending,
  botRowId,
}: {
  model: MenuModel
  pending: boolean
  botRowId: number | null
}) {
  return (
    <DropdownMenuPrimitive.RadioItem
      value={model.key}
      disabled={model.refusal !== null}
      title={model.refusal ?? model.signIn ?? undefined}
      aria-description={model.signIn ?? undefined}
      onSelect={(event) => event.preventDefault()}
      className={cn(MENU_ROW, 'data-[state=checked]:bg-foreground/[0.06]')}
    >
      <span className="min-w-0 truncate">{model.label}</span>
      {model.signIn ? (
        <span className={cn(META, 'text-warning')} aria-hidden>
          Sign in
        </span>
      ) : null}
      {model.row?.is_default ? (
        <span className="shrink-0 rounded-[4px] bg-foreground/[0.08] px-1.5 text-[11px] leading-[18px] text-muted-foreground">
          Default
        </span>
      ) : null}
      {model.row && model.row.id === botRowId ? (
        <span className="shrink-0 text-[12px] leading-4 text-muted-foreground">(bot's model)</span>
      ) : null}
      {pending ? (
        <Loader2
          size={14}
          className="ms-auto shrink-0 animate-spin text-muted-foreground"
          aria-hidden
        />
      ) : (
        <DropdownMenuPrimitive.ItemIndicator className="icon-swap-in ms-auto flex shrink-0 text-primary">
          <Check size={14} aria-hidden />
        </DropdownMenuPrimitive.ItemIndicator>
      )}
    </DropdownMenuPrimitive.RadioItem>
  )
}

function SignInLink({ sentence }: { sentence: string }) {
  return (
    <DropdownMenuPrimitive.Item asChild>
      <Link
        to={sectionPath('engines')}
        className="rounded-md px-2 py-1 text-[12px] leading-4 text-warning underline-offset-2 outline-none select-none data-[highlighted]:bg-foreground/[0.06] data-[highlighted]:underline"
      >
        {sentence}
      </Link>
    </DropdownMenuPrimitive.Item>
  )
}

function ModelPage({ ai, currentKey, botRowId, pending, failure, onPick, onBack }: ModelPageProps) {
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState(false)
  const labelId = useId()
  const listing = modelListing(ai, query, expanded, currentKey)
  const byKey = new Map(listing.shown.map((model) => [model.key, model]))
  const yours = listing.shown.filter((model) => model.row !== null)
  const others = listing.shown.filter((model) => model.row === null)
  const groups: Array<{ title: string; models: MenuModel[] }> = [
    { title: 'Your models', models: yours },
    {
      title: yours.length > 0 ? `More from ${ai.title}` : 'Models',
      models: others,
    },
  ].filter((group) => group.models.length > 0)
  return (
    <div data-model-page className="flex min-h-0 flex-1 flex-col">
      <PageHead title={ai.title} onBack={onBack} />
      {ai.models.length > SEARCH_ABOVE || ai.typed ? (
        <SearchField
          value={query}
          onChange={setQuery}
          placeholder={ai.typed ? 'Search, or type provider/model' : 'Search models'}
        />
      ) : null}
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto p-1.5">
        {ai.refusal ? (
          <p className="px-2 pb-1 text-[12px] leading-4 text-muted-foreground">{ai.refusal}</p>
        ) : null}
        {[...new Set(ai.models.flatMap((model) => (model.signIn ? [model.signIn] : [])))].map(
          (sentence) => (
            <SignInLink key={sentence} sentence={sentence} />
          )
        )}
        {failure ? (
          <p role="alert" className="px-2 pb-1 text-[12px] leading-4 text-destructive">
            {failure}
          </p>
        ) : null}
        <DropdownMenuPrimitive.RadioGroup
          value={currentKey ?? ''}
          onValueChange={(key) => {
            const model = byKey.get(key)
            if (model) onPick(model)
          }}
          className="flex flex-col gap-0.5"
        >
          {groups.map((group, index) => (
            <Fragment key={group.title}>
              <div
                id={`${labelId}-${index}`}
                className={cn(CAPS, 'flex h-6 shrink-0 items-end px-2 pb-1 text-muted-foreground')}
              >
                {group.title}
              </div>
              <DropdownMenuPrimitive.Group
                aria-labelledby={`${labelId}-${index}`}
                className="flex flex-col gap-0.5"
              >
                {group.models.map((model) => (
                  <ModelRowItem
                    key={model.key}
                    model={model}
                    pending={pending === model.key}
                    botRowId={botRowId}
                  />
                ))}
              </DropdownMenuPrimitive.Group>
            </Fragment>
          ))}
        </DropdownMenuPrimitive.RadioGroup>
        {listing.matches === 0 ? (
          <p className="px-2 py-5 text-center text-[13px] leading-[18px] text-muted-foreground">
            No model matches “{query.trim()}”
          </p>
        ) : null}
        {ai.models.length === 0 ? (
          <p className="px-2 py-5 text-center text-[13px] leading-[18px] text-muted-foreground">
            {ai.title} lists no models yet. Check it again in Agent settings.
          </p>
        ) : null}
        {listing.hidden > 0 ||
        (expanded && listing.matches === null && listing.total > SUGGESTED + 1) ? (
          <FoldRow
            expanded={expanded}
            count={listing.total}
            onToggle={() => setExpanded((open) => !open)}
          />
        ) : null}
        {listing.matches !== null ? (
          <output className="sr-only">
            {listing.matches} {listing.matches === 1 ? 'model matches' : 'models match'}
          </output>
        ) : null}
      </div>
    </div>
  )
}

function useMenuAis(hideEngines: boolean, pin: ConversationPin) {
  const models = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    staleTime: 60_000,
  })
  const catalog = useQuery({
    queryKey: agentQueryKeys.modelCatalog(),
    queryFn: listModelCatalog,
    staleTime: 60_000,
  })
  const rows = useMemo(() => models.data ?? [], [models.data])
  const usesEngines =
    !hideEngines &&
    (rows.some((row) => row.provider_kind === 'engine') ||
      (catalog.data ?? []).some((ai) => ai.key.startsWith('engine:')))
  const titles = useEngineTitles(usesEngines)
  const readiness = useEngineReadiness(usesEngines)
  const ais = useMemo(
    () => menuAis(rows, catalog.data, { titles, readiness, pin, hideEngines }),
    [rows, catalog.data, titles, readiness, pin, hideEngines]
  )
  const loading = models.isLoading || (ais.length === 0 && catalog.isLoading)
  return { rows, ais, titles, readiness, loading }
}

function useCatalogPick() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (model: MenuModel) => pickCatalogModel(model.aiKey, model.name),
    onSuccess: (row) => {
      queryClient.setQueryData<AgentModel[]>(agentQueryKeys.models(), (old) =>
        old && !old.some((entry) => entry.id === row.id) ? [...old, row] : old
      )
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
    },
  })
}

interface Selection {
  /** The row the pill names: the pick, else the followed bot's, else the default. */
  selected: AgentModel | null
  /** The row a following chat or bot runs on; null when nothing is followed. */
  followModel: AgentModel | null
  /** The followed bot's row, tagged in the model list. */
  botRowId: number | null
  showFollow: boolean
  followsDefault: boolean
  /** The selected row as the menu lists it, and its AI. */
  ai: MenuAi | null
  model: MenuModel | null
}

function selectionOf(
  rows: AgentModel[],
  ais: MenuAi[],
  value: number | null,
  follow: FollowBot | undefined,
  scope: 'chat' | 'bot'
): Selection {
  const enabled = rows.filter((row) => row.enabled)
  const defaultRow = enabled.find((row) => row.is_default) ?? null
  const followsDefault = scope === 'bot' && !follow
  const showFollow = Boolean(follow) || followsDefault
  const fallbackId = follow?.modelId ?? defaultRow?.id ?? null
  const selected = enabled.find((row) => row.id === (value ?? fallbackId)) ?? defaultRow
  const followModel = showFollow ? (enabled.find((row) => row.id === fallbackId) ?? null) : null
  const found = findRow(ais, selected?.id ?? null)
  return {
    selected,
    followModel,
    botRowId: follow ? fallbackId : null,
    showFollow,
    followsDefault,
    ai: found.ai,
    model: found.model,
  }
}

interface MainPageProps {
  selection: Selection
  label: string
  refusal: string | null
  follow: FollowBot | undefined
  followRefusal: string | null
  following: boolean
  effort: ReasoningEffort
  onEffortChange?: (effort: ReasoningEffort) => void
  onManage?: () => void
  onFollow: () => void
  onOpen: (page: Page) => void
}

function MainPage({
  selection,
  label,
  refusal,
  follow,
  followRefusal,
  following,
  effort,
  onEffortChange,
  onManage,
  onFollow,
  onOpen,
}: MainPageProps) {
  const { ai } = selection
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {selection.showFollow ? (
        <FollowRow
          label={follow ? `Use ${follow.botName}'s model` : 'Use the default model'}
          followModel={selection.followModel}
          refusal={followRefusal}
          checked={following}
          onPick={onFollow}
        />
      ) : null}
      <div className="flex flex-col gap-0.5 p-1.5">
        <PageRow
          mark={aiMark(ai)}
          label="AI"
          value={ai?.title ?? 'Choose an AI'}
          warning={ai?.refusal ?? null}
          onOpen={() => onOpen('ai')}
        />
        <PageRow
          mark={Sparkles}
          label="Model"
          value={label}
          warning={ai?.refusal ? null : refusal}
          onOpen={() => onOpen('model')}
        />
      </div>
      {onEffortChange && selection.selected ? (
        <Thinking
          effort={effort}
          onEffortChange={onEffortChange}
          canReason={selection.selected.supports_reasoning ?? false}
          modelName={label}
        />
      ) : null}
      {onManage ? <ManageRow onManage={onManage} /> : null}
    </div>
  )
}

function focusFirstItem(content: HTMLElement | null) {
  requestAnimationFrame(() => {
    const target =
      content?.querySelector<HTMLElement>('[role="menuitemradio"][data-state="checked"]') ??
      content?.querySelector<HTMLElement>(
        '[role^="menuitem"]:not([data-disabled]):not([aria-disabled="true"])'
      )
    target?.focus()
  })
}

/** The menu's page, the AI being browsed, and a pick that adds a row first when it has none. */
function useMenuState(
  onChange: (modelId: number | null) => void,
  onEffortChange: ((effort: ReasoningEffort) => void) | undefined
) {
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState<Page>('main')
  const [browsing, setBrowsing] = useState<string | null>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const picks = useRef(0)
  const adding = useRef(false)
  const add = useCatalogPick()

  const go = (next: Page, ai: string | null = browsing) => {
    setPage(next)
    setBrowsing(ai)
    setFailure(null)
    focusFirstItem(contentRef.current)
  }

  const close = () => {
    setOpen(false)
    setPage('main')
    setBrowsing(null)
    setFailure(null)
  }

  const picked = (rowId: number | null, reasons: boolean) => {
    onChange(rowId)
    if (onEffortChange && reasons) go('main', null)
    else close()
  }

  const choose = (rowId: number | null, reasons: boolean) => {
    picks.current += 1
    picked(rowId, reasons)
  }

  const pick = (model: MenuModel) => {
    if (model.row) {
      setFailure(null)
      choose(model.row.id, model.reasoning)
      return
    }
    if (adding.current) return
    adding.current = true
    setFailure(null)
    picks.current += 1
    const turn = picks.current
    setPending(model.key)
    add.mutate(model, {
      onSuccess: (row) => {
        if (picks.current === turn) picked(row.id, row.supports_reasoning)
      },
      onError: (cause) => {
        if (picks.current !== turn) return
        setFailure(agentErrorMessage(cause, `OpenAlgo could not add ${model.label}. Try again.`))
      },
      onSettled: () => {
        adding.current = false
        setPending(null)
      },
    })
  }

  return {
    open,
    setOpen,
    page,
    browsing,
    pending,
    failure,
    contentRef,
    go,
    close,
    picked: choose,
    pick,
  }
}

type MenuState = ReturnType<typeof useMenuState>

interface MenuPagesProps {
  menu: MenuState
  ais: MenuAi[]
  selection: Selection
  value: number | null
  label: string
  refusal: string | null
  follow: FollowBot | undefined
  followRefusal: string | null
  effort: ReasoningEffort
  onEffortChange?: (effort: ReasoningEffort) => void
  onManage?: () => void
}

function MenuPages({ menu, ais, selection, value, ...main }: MenuPagesProps) {
  const following = selection.showFollow && value === null
  if (menu.page === 'ai') {
    return (
      <AiPage
        ais={ais}
        currentKey={selection.ai?.key ?? null}
        onBrowse={(key) => menu.go('model', key)}
        onBack={() => menu.go('main', null)}
      />
    )
  }
  if (menu.page === 'model') {
    const browsed = ais.find((ai) => ai.key === menu.browsing) ?? selection.ai ?? ais[0]
    return (
      <ModelPage
        key={browsed.key}
        ai={browsed}
        currentKey={following ? null : (selection.model?.key ?? null)}
        botRowId={selection.botRowId}
        pending={menu.pending}
        failure={menu.failure}
        onPick={menu.pick}
        onBack={() => menu.go(menu.browsing ? 'ai' : 'main')}
      />
    )
  }
  return (
    <MainPage
      selection={selection}
      following={following}
      onFollow={() => menu.picked(null, false)}
      onOpen={(next) => menu.go(next)}
      {...main}
    />
  )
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
  const { rows, ais, titles, readiness, loading } = useMenuAis(hideEngines, pin)
  const menu = useMenuState(onChange, onEffortChange)

  if (ais.length === 0) {
    return (
      <Placeholder text={loading ? 'Loading models' : 'No enabled model'} className={className} />
    )
  }

  const selection = selectionOf(rows, ais, value, follow, scope)
  const { selected } = selection
  const label = modelLabel(selected) || 'Select a model'
  const onPlan = isSubscriptionModel(selected?.model_name)
  const refusal =
    pinRefusal(selected, pin, titles) ??
    turnRefusal(selected, readiness) ??
    selected?.sign_in_needed ??
    null
  const canReason = selected?.supports_reasoning ?? false

  return (
    <DropdownMenu
      open={menu.open}
      onOpenChange={(next) => (next ? menu.setOpen(true) : menu.close())}
    >
      <PickerTrigger
        label={label}
        followsDefault={selection.followsDefault && value === null && selected !== null}
        onPlan={onPlan}
        effort={effort}
        showEffort={Boolean(onEffortChange) && canReason}
        mark={aiMark(selection.ai)}
        title={triggerTitle(refusal, onPlan, follow, selection.followsDefault, value)}
        disabled={disabled}
        variant={variant}
        className={className}
      />

      <DropdownMenuContent
        align="end"
        sideOffset={6}
        ref={menu.contentRef}
        aria-label="Choose model"
        onEscapeKeyDown={(event) => {
          if (menu.page !== 'main') {
            event.preventDefault()
            menu.go('main', null)
          }
        }}
        className="flex max-h-[min(560px,var(--radix-dropdown-menu-content-available-height))] w-[340px] max-w-[calc(100vw-16px)] flex-col overflow-hidden rounded-xl border-foreground/[0.08] p-0 shadow-lg"
      >
        <MenuPages
          menu={menu}
          ais={ais}
          selection={selection}
          value={value}
          label={label}
          refusal={refusal}
          follow={follow}
          followRefusal={pinRefusal(selection.followModel, pin, titles)}
          effort={effort}
          onEffortChange={onEffortChange}
          onManage={onManage}
        />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

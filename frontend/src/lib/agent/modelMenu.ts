import type { AgentModel, CatalogAi, ProviderKind } from '@/api/agent'
import {
  type ConversationPin,
  type EngineReadiness,
  type EngineTitles,
  isEngineModel,
  pinRefusal,
  turnRefusal,
} from '@/lib/agent/engines'
import { modelProviders, RAIL_SECTIONS, type RailSection } from '@/lib/agent/modelProviders'
import { typedModelLabel, typedModelName } from '@/lib/agent/typedModel'

/** How many of an AI's models show before "Show all". */
export const SUGGESTED = 4

/** Past this many models an AI's list grows a search box. */
export const SEARCH_ABOVE = 8

/** One model the menu offers: a row the trader already has, or one its AI lists. */
export interface MenuModel {
  /** Unique across AIs: the AI's key and the row's id, or the model's stored name until it has a row. */
  key: string
  aiKey: string
  name: string
  label: string
  reasoning: boolean
  /** The model row that stores it; null until it is first picked. */
  row: AgentModel | null
  /** Why it cannot answer in this conversation now; null when it can. */
  refusal: string | null
  /** The sign-in its engine lacks for it, as a turn on it would be refused; it stays pickable. */
  signIn: string | null
}

/** One connected provider or engine, with every model it offers. */
export interface MenuAi {
  key: string
  title: string
  section: RailSection
  defaultName: string | null
  models: MenuModel[]
  /** Why none of its models can answer here now; null when one can. */
  refusal: string | null
  /** How a model typed by hand is named, for an engine that runs models its list lacks. */
  typed: CatalogAi['typed']
}

export interface MenuContext {
  titles: EngineTitles
  readiness: EngineReadiness
  pin: ConversationPin
  hideEngines: boolean
}

type Draft = Omit<MenuModel, 'refusal' | 'signIn'>

function rowLabel(row: AgentModel): string {
  return row.display_name || row.model_name
}

function fromRow(aiKey: string, row: AgentModel): Draft {
  return {
    key: `${aiKey}\nrow:${row.id}`,
    aiKey,
    name: row.model_name,
    label: rowLabel(row),
    reasoning: row.supports_reasoning,
    row,
  }
}

function refusalOf(model: Draft, ctx: MenuContext): string | null {
  const kind: ProviderKind = model.aiKey.startsWith('engine:') ? 'engine' : 'litellm'
  const identity = model.row ?? {
    provider_kind: kind,
    model_name: model.name,
    display_name: model.label,
  }
  return pinRefusal(identity, ctx.pin, ctx.titles) ?? turnRefusal(identity, ctx.readiness)
}

/**
 * Every AI the menu offers, in rail order: the trader's enabled rows grouped by
 * the AI they run on, joined by each connected AI's full list once the catalog
 * answers. Until it does, or if it fails, the rows alone are offered.
 */
export function menuAis(
  rows: AgentModel[],
  catalog: CatalogAi[] | undefined,
  ctx: MenuContext
): MenuAi[] {
  const enabled = rows.filter((row) => row.enabled && !(ctx.hideEngines && isEngineModel(row)))
  const byId = new Map(enabled.map((row) => [row.id, row]))
  const known = new Set(rows.map((row) => row.id))
  const drafts = new Map<string, Omit<MenuAi, 'models' | 'refusal'> & { models: Draft[] }>()
  for (const provider of modelProviders(enabled, ctx.titles)) {
    drafts.set(provider.key, {
      key: provider.key,
      title: provider.title,
      section: provider.section,
      defaultName: null,
      models: provider.models.map((row) => fromRow(provider.key, row)),
      typed: null,
    })
  }
  for (const ai of catalog ?? []) {
    if (ctx.hideEngines && ai.key.startsWith('engine:')) continue
    const models: Draft[] = ai.models.flatMap((model) => {
      if (model.row_id !== null && known.has(model.row_id)) {
        const row = byId.get(model.row_id)
        return row ? [fromRow(ai.key, row)] : []
      }
      return [
        {
          key: `${ai.key}\n${model.name}`,
          aiKey: ai.key,
          name: model.name,
          label: model.label,
          reasoning: model.reasoning,
          row: null,
        },
      ]
    })
    const listed = new Set(models.map((model) => model.row?.id))
    const unlisted = (drafts.get(ai.key)?.models ?? []).filter(
      (model) => model.row && !listed.has(model.row.id)
    )
    drafts.set(ai.key, {
      key: ai.key,
      title: ai.title,
      section: ai.section,
      defaultName: ai.default,
      models: [...models, ...unlisted],
      typed: ai.typed ?? null,
    })
  }
  const order = RAIL_SECTIONS.map((entry) => entry.section)
  return [...drafts.values()]
    .sort((a, b) => order.indexOf(a.section) - order.indexOf(b.section))
    .map((ai) => {
      const models = ai.models.map((model) => ({
        ...model,
        refusal: refusalOf(model, ctx),
        signIn: model.row?.sign_in_needed ?? null,
      }))
      const refused = models.length > 0 && models.every((model) => model.refusal !== null)
      return { ...ai, models, refusal: refused ? models[0].refusal : null }
    })
}

/** The models in the order the menu suggests them: the trader's own first, then the AI's default, then the rest. */
export function orderedModels(ai: MenuAi): MenuModel[] {
  const rank = (model: MenuModel) => {
    if (model.row) return 0
    return model.name === ai.defaultName ? 1 : 2
  }
  return ai.models
    .map((model, index) => ({ model, index }))
    .sort((a, b) => rank(a.model) - rank(b.model) || a.index - b.index)
    .map(({ model }) => model)
}

export interface ModelListing {
  shown: MenuModel[]
  /** How many models "Show all" would add; 0 when nothing is folded away. */
  hidden: number
  total: number
  /** How many match a typed search; null with no search. */
  matches: number | null
}

/**
 * What an AI's model list shows: four suggestions and the model in use, the
 * rest behind "Show all" when more than one is folded away, or every match of
 * a search.
 */
export function modelListing(
  ai: MenuAi,
  query: string,
  expanded: boolean,
  currentKey: string | null
): ModelListing {
  const ordered = orderedModels(ai)
  const total = ordered.length
  const needle = query.trim().toLowerCase()
  if (needle) {
    const shown = ordered.filter((model) =>
      `${model.label} ${model.name}`.toLowerCase().includes(needle)
    )
    const typed = typedModel(ai, query)
    if (typed) shown.push(typed)
    return { shown, hidden: 0, total, matches: shown.length }
  }
  if (expanded) return { shown: ordered, hidden: 0, total, matches: null }
  const suggested = ordered.filter((model, index) => index < SUGGESTED || model.key === currentKey)
  const hidden = total - suggested.length
  if (hidden <= 1) return { shown: ordered, hidden: 0, total, matches: null }
  return { shown: suggested, hidden, total, matches: null }
}

/** The model typed in the search box, offered by hand when the AI runs it and lists no model of that name. */
function typedModel(ai: MenuAi, query: string): MenuModel | null {
  if (!ai.typed) return null
  const name = typedModelName(ai.typed, query)
  if (name === null) return null
  const id = name.slice(ai.typed.name_prefix.length)
  const plain = `${ai.typed.name_prefix.slice(0, ai.typed.name_prefix.indexOf('/') + 1)}${id}`
  if (ai.models.some((model) => model.name === name || model.name === plain)) return null
  const like = ai.models[0]
  return {
    key: `${ai.key}\n${name}`,
    aiKey: ai.key,
    name,
    label: typedModelLabel(id),
    reasoning: like?.reasoning ?? false,
    row: null,
    refusal: ai.refusal,
    signIn: null,
  }
}

/** The menu model a row is, and the AI it runs on; nulls when no AI lists it. */
export function findRow(
  ais: MenuAi[],
  rowId: number | null
): { ai: MenuAi | null; model: MenuModel | null } {
  if (rowId === null) return { ai: null, model: null }
  for (const ai of ais) {
    const model = ai.models.find((entry) => entry.row?.id === rowId)
    if (model) return { ai, model }
  }
  return { ai: null, model: null }
}

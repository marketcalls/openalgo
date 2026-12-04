/**
 * Engine model rows in the chat: which conversation takes which model, and
 * the plain-text name each engine is shown by.
 *
 * An engine row is `provider_kind: 'engine'` with a `model_name` of
 * `<engine kind>/<model id>` or `<engine kind>/default`. An engine's title is
 * read from the engines listing and nowhere else.
 */

import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { AgentModel } from '@/api/agent'
import { engineQueryKeys, getEngines } from '@/api/agentEngines'

type ModelIdentity = Pick<AgentModel, 'provider_kind' | 'model_name'>

/** Engine kind to its plain-text title. */
export type EngineTitles = ReadonlyMap<string, string>

/**
 * Which models a conversation can still take, as the chat route decides it.
 *
 * - `null`: a new or empty conversation takes any model.
 * - `{ engine }`: its first engine turn pinned it to that engine.
 * - `'api'`: it has API-model turns, so it takes no engine.
 */
export type ConversationPin = { engine: string } | 'api' | null

const API_MODELS = 'API models'

const UNKNOWN_ENGINE = 'an engine'

export function isEngineModel(
  model: Pick<AgentModel, 'provider_kind'> | null | undefined
): boolean {
  return model?.provider_kind === 'engine'
}

/** The engine kind an engine row runs on, or null for an API model. */
export function engineKindOf(model: ModelIdentity | null | undefined): string | null {
  if (!model || !isEngineModel(model)) return null
  const cut = model.model_name.indexOf('/')
  return cut > 0 ? model.model_name.slice(0, cut) : null
}

export function conversationPin(
  engineKind: string | null | undefined,
  hasTurns: boolean
): ConversationPin {
  if (engineKind) return { engine: engineKind }
  return hasTurns ? 'api' : null
}

/** The engine's title, or a neutral phrase while the listing has not answered. */
export function engineTitle(titles: EngineTitles, kind: string | null | undefined): string {
  return (kind && titles.get(kind)) || UNKNOWN_ENGINE
}

function runsOn(model: ModelIdentity, titles: EngineTitles): string {
  return isEngineModel(model) ? engineTitle(titles, engineKindOf(model)) : API_MODELS
}

/**
 * Why the open conversation refuses a model, in the chat route's own sentence.
 *
 * @returns The sentence, or null when the conversation takes the model.
 */
export function pinRefusal(
  model: ModelIdentity | null | undefined,
  pin: ConversationPin,
  titles: EngineTitles
): string | null {
  if (!model || pin === null) return null
  if (pin === 'api' && !isEngineModel(model)) return null
  if (pin !== 'api' && engineKindOf(model) === pin.engine) return null
  const current = pin === 'api' ? API_MODELS : engineTitle(titles, pin.engine)
  return `This conversation runs on ${current}. Start a new conversation to use ${runsOn(model, titles)}.`
}

/**
 * Which engines answer chats now, from the same listing; null until it answers,
 * so no row is refused on a guess.
 */
export type EngineSwitches = { preview: boolean; on: ReadonlySet<string> } | null

function useEngineListing(enabled: boolean) {
  return useQuery({
    queryKey: engineQueryKeys.list(),
    queryFn: getEngines,
    enabled,
    staleTime: 60_000,
  }).data
}

/**
 * Every engine's title, from the listing the Engines panel reads.
 *
 * @param enabled - False skips the request, for a page with no engine rows.
 */
export function useEngineTitles(enabled: boolean): EngineTitles {
  const data = useEngineListing(enabled)
  return useMemo(
    () => new Map((data?.engines ?? []).map((engine) => [engine.kind, engine.title])),
    [data]
  )
}

/** The preview and each engine's chat switch, from the listing the Engines panel reads. */
export function useEngineSwitches(enabled: boolean): EngineSwitches {
  const data = useEngineListing(enabled)
  return useMemo(
    () =>
      data
        ? {
            preview: data.preview,
            on: new Set(
              data.engines.filter((engine) => engine.enabled).map((engine) => engine.kind)
            ),
          }
        : null,
    [data]
  )
}

/**
 * Why an engine row cannot answer now because of a switch, in the chat route's
 * own sentence.
 *
 * @returns The sentence, or null for an API model, a row whose engine is on,
 *   or while the listing has not answered.
 */
export function switchRefusal(
  model: ModelIdentity | null | undefined,
  switches: EngineSwitches,
  titles: EngineTitles
): string | null {
  if (!model || !switches || !isEngineModel(model)) return null
  const kind = engineKindOf(model)
  const title = engineTitle(titles, kind)
  if (!switches.preview) {
    return `Chats on ${title} are a preview, and the preview is switched off on this server. Choose an API model in a new conversation.`
  }
  if (kind === null || !switches.on.has(kind)) {
    return `${title} is switched off for chats. Turn it on in Settings, Engines.`
  }
  return null
}

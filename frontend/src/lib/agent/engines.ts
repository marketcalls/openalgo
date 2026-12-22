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
import { type AgentModel, agentQueryKeys, listModels } from '@/api/agent'
import {
  type EngineKind,
  type EngineSnapshot,
  engineQueryKeys,
  getEngines,
} from '@/api/agentEngines'
import { storedRow } from './nextTurn'
import type { AgentMessage } from './useAgentStream'

type ModelIdentity = Pick<AgentModel, 'provider_kind' | 'model_name'>

type EngineRowIdentity = Pick<AgentModel, 'provider_kind' | 'model_name' | 'display_name'>

/** Engine kind to its plain-text title. */
export type EngineTitles = ReadonlyMap<string, string>

/**
 * Which models a conversation can still take, as the chat route decides it.
 *
 * - `null`: a new conversation, or one holding only routine reports, takes any model.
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

/**
 * Whether a model was asked or answered in the messages the page holds, as the
 * chat route reads a chat. A routine's report and what a Code routine's run
 * printed are written outside any turn there, so neither is one; an AI
 * routine's run opens its chat with its own turn's question. A message the
 * server never stored, the question of a refused send, is none either.
 */
export function holdsTurns(
  messages: readonly Pick<AgentMessage, 'id' | 'runId' | 'report' | 'origin'>[]
): boolean {
  return messages.some(
    (message) =>
      (storedRow(message.id) > 0 || message.runId !== null) &&
      message.report === null &&
      message.origin !== 'code_run'
  )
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

/** The engines the chat route lets answer in this release; the others' chats come later. */
export const CHAT_ENGINES: ReadonlySet<EngineKind> = new Set<EngineKind>([
  'claude_code',
  'codex',
  'opencode',
  'antigravity',
])

/**
 * Each engine as the listing last saw it; null until it answers, so no row is
 * refused on a guess.
 */
export type EngineReadiness = {
  engines: ReadonlyMap<string, EngineSnapshot>
} | null

function useEngineListing(enabled: boolean) {
  return useQuery({
    queryKey: engineQueryKeys.list(),
    queryFn: getEngines,
    enabled,
    staleTime: 60_000,
  }).data
}

/**
 * Every engine's title, from the listing Agent settings reads.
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

/** Every engine, from the listing Agent settings reads. */
export function useEngineReadiness(enabled: boolean): EngineReadiness {
  const data = useEngineListing(enabled)
  return useMemo(
    () => (data ? { engines: new Map(data.engines.map((engine) => [engine.kind, engine])) } : null),
    [data]
  )
}

/** Why the engine's program cannot answer now, in the chat route's own sentence, or null. */
function programRefusal(engine: EngineSnapshot): string | null {
  const { title } = engine
  if (engine.checked_at === null) {
    return `OpenAlgo has not checked ${title} yet. Choose Check again in Agent settings, then try once more.`
  }
  if (!engine.available) {
    return engine.unavailable_reason?.trim() || `${title} is not available on this server.`
  }
  if (!engine.installed || engine.version === null) {
    return `${title} is not installed on the machine running OpenAlgo. Install it, choose Check again in Agent settings, then try once more.`
  }
  if (engine.needs_update) {
    return (
      engine.reason?.trim() || `Update ${title} on the machine running OpenAlgo, then try again.`
    )
  }
  if (engine.signed_in === false) {
    return `${title} is signed out on the machine running OpenAlgo. Sign in to it as Agent settings shows, then choose Check again.`
  }
  return null
}

/** The routes' sentence for an engine outside {@link CHAT_ENGINES}, for a turn, Enable or Test. */
export function laterUpdateSentence(title: string): string {
  return `${title} chats come in a later update.`
}

/** The chat route's sentence for an engine whose program changed since its safety test. */
export function changedSinceTestSentence(title: string): string {
  return `${title} changed since its safety test. Run Test again in Agent settings.`
}

/** The chat route's sentence while OpenAlgo safety-tests an updated engine again by itself. */
export function retestingSentence(title: string): string {
  return `${title} was updated and is being safety-tested again. Try again in a minute.`
}

/** The chat route's sentence while an engine that has not passed is in its safety test. */
export function checkingSentence(title: string): string {
  return `OpenAlgo is running ${title}'s safety check. Try again in a minute.`
}

/** The chat route's sentence for an engine that passed its safety test and was then switched off. */
export function offSentence(title: string): string {
  return `${title} is off. Run Test in Agent settings to use it in chats again.`
}

/**
 * Why the chat route would refuse a turn on an engine row now, in its own
 * sentence: its chats come later, it is kept off after using its own tools, it
 * has not passed its safety test or is switched off, or its program is not
 * checked, not available, not installed, outdated or signed out, or changed
 * since its test, which OpenAlgo may be testing again.
 *
 * @returns The sentence, or null for an API model, an engine that can answer,
 *   or while the listing has not answered.
 */
export function turnRefusal(
  model: EngineRowIdentity | null | undefined,
  readiness: EngineReadiness
): string | null {
  if (!model || !readiness || !isEngineModel(model)) return null
  const kind = engineKindOf(model)
  const engine = kind === null ? undefined : readiness.engines.get(kind)
  if (!engine) {
    return `${model.display_name} does not name an engine OpenAlgo knows. Remove it from the model list, then pick the engine again in a chat's model menu.`
  }
  const { title } = engine
  if (!CHAT_ENGINES.has(engine.kind)) return laterUpdateSentence(title)
  if (engine.confinement === 'cannot_confine') {
    return `${title} used one of its own tools, so it answers no chat until it passes the safety test.`
  }
  if (
    engine.confinement === 'untested' &&
    !engine.changed_since_test &&
    (engine.testing || engine.test_waiting)
  ) {
    return checkingSentence(title)
  }
  if (engine.changed_since_test) {
    return (
      programRefusal(engine) ??
      (engine.retesting ? retestingSentence(title) : changedSinceTestSentence(title))
    )
  }
  if (engine.confinement !== 'confined') {
    return `Run the safety test for ${title} in Agent settings, before chatting with it.`
  }
  if (!engine.enabled) return offSentence(title)
  return programRefusal(engine)
}

/**
 * Why the Agent chat cannot answer on any of its engine rows, in the chat
 * route's sentence, for the setup screen of an install whose models are all
 * engines; undefined when there is no engine row or the listing has not
 * answered.
 *
 * @param enabled - False skips both requests, for an instance that is configured.
 */
export function useEngineSetupReason(enabled: boolean): string | undefined {
  const models = useQuery({
    queryKey: agentQueryKeys.models(),
    queryFn: listModels,
    enabled,
  }).data
  const rows = useMemo(
    () => (models ?? []).filter((model) => model.enabled && isEngineModel(model)),
    [models]
  )
  const readiness = useEngineReadiness(enabled && rows.length > 0)
  if (!enabled) return undefined
  for (const row of rows) {
    const refusal = turnRefusal(row, readiness)
    if (refusal) return refusal
  }
  return undefined
}

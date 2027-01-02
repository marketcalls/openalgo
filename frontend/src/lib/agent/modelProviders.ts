import type { AgentModel } from '@/api/agent'
import { type EngineTitles, engineKindOf, engineTitle, isEngineModel } from '@/lib/agent/engines'
import { isSubscriptionModel } from '@/lib/agent/subscription'

/** Where a provider sits in the picker's rail: a sign-in, an API key, or this computer. */
export type RailSection = 'cloud' | 'api' | 'local'

export const RAIL_SECTIONS: ReadonlyArray<{ section: RailSection; title: string }> = [
  { section: 'cloud', title: 'Cloud' },
  { section: 'api', title: 'API keys' },
  { section: 'local', title: 'Local' },
]

export interface ModelProvider {
  key: string
  title: string
  section: RailSection
  models: AgentModel[]
}

const KIND_TITLES: Record<string, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  ollama: 'Ollama',
  openai_compatible: 'OpenAI-compatible',
  litellm: 'LiteLLM',
  command_code: 'Command Code',
}

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '0.0.0.0', 'host.docker.internal'])

function runsLocally(model: AgentModel): boolean {
  if (model.provider_kind === 'ollama') return true
  if (model.provider_kind !== 'openai_compatible' || !model.base_url) return false
  try {
    return LOCAL_HOSTS.has(new URL(model.base_url).hostname)
  } catch {
    return false
  }
}

function litellmTitle(prefix: string): string {
  const name = prefix.replace(/[_-]+/g, ' ')
  return name.charAt(0).toUpperCase() + name.slice(1)
}

/** The provider a model is listed under; an engine is a provider of its own. */
export function providerOf(model: AgentModel, titles: EngineTitles): Omit<ModelProvider, 'models'> {
  if (isEngineModel(model)) {
    const kind = engineKindOf(model)
    return { key: `engine:${kind}`, title: engineTitle(titles, kind), section: 'cloud' }
  }
  if (isSubscriptionModel(model.model_name)) {
    return { key: 'plan', title: 'ChatGPT plan', section: 'cloud' }
  }
  if (model.provider_kind === 'litellm') {
    const [prefix] = model.model_name.split('/', 1)
    if (prefix && prefix !== model.model_name) {
      return { key: `litellm:${prefix}`, title: litellmTitle(prefix), section: 'api' }
    }
  }
  const section = runsLocally(model) ? 'local' : 'api'
  return {
    key: `${section}:${model.provider_kind}`,
    title: KIND_TITLES[model.provider_kind] ?? model.provider_kind,
    section,
  }
}

/** The models by provider: sign-ins first, then API keys, then this computer, each in list order. */
export function modelProviders(models: AgentModel[], titles: EngineTitles): ModelProvider[] {
  const byKey = new Map<string, ModelProvider>()
  for (const model of models) {
    const provider = providerOf(model, titles)
    const found = byKey.get(provider.key)
    if (found) found.models.push(model)
    else byKey.set(provider.key, { ...provider, models: [model] })
  }
  const order = RAIL_SECTIONS.map((entry) => entry.section)
  return [...byKey.values()].sort((a, b) => order.indexOf(a.section) - order.indexOf(b.section))
}

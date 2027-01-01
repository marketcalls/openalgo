import type {
  AgentModel,
  ChannelListing,
  ChatAppKind,
  ChatGptStatus,
  VoiceConfig,
  WebSearchConfig,
  WebSearchProvider,
  WebSearchProviderId,
} from '@/api/agent'
import type { EngineSnapshot } from '@/api/agentEngines'
import { CHAT_ENGINES, isEngineModel } from '@/lib/agent/engines'
import type { ChatGptPanelState } from './chatGptSignIn'
import { changedSinceTest, engineRowState } from './engineRowState'
import { downloaded, setUpAgain, setUpStarts, whyNotRunning } from './engineSetUp'

/** A row's one line: a few plain words, with a dot when it is ready or needs the trader. */
export interface RowStatus {
  tone: 'ready' | 'attention' | null
  text: string
}

/** What a row's button says: Manage once it works, Set up while it does not. */
export type RowAction = 'Set up' | 'Manage'

function withAccount(text: string, account: string | null | undefined): string {
  return account ? `${text} · ${account}` : text
}

const OFF: RowStatus = { tone: 'attention', text: 'Off. Run its safety test to use it again' }

function sentences(...parts: (string | null | undefined)[]): string {
  return parts
    .map((part) => part?.trim())
    .filter(Boolean)
    .map((part) => (/[.!?]$/.test(part as string) ? part : `${part}.`))
    .join(' ')
}

/** `text`, then what a press of Set up starts and spends, if the row shows it and it starts anything. */
function thenStarts(text: string, engine: EngineSnapshot, open: boolean): string {
  const starts = open ? null : setUpStarts(engine)
  return starts ? sentences(text, starts) : text
}

/** Why the last safety test stopped, then what runs it again. Some engines' own sentences end in "Try again." */
function thenAgain(why: string, engine: EngineSnapshot): string {
  return sentences(why.replace(/\s*Try again\.\s*$/, ''), setUpAgain(engine))
}

function notInstalled(engine: EngineSnapshot, open: boolean): RowStatus {
  const copy = engine.own_copy
  if (copy?.state === 'installing') return { tone: null, text: downloaded(engine, copy) }
  if (engine.checking) {
    const looking = `Looking for ${engine.title} on this machine`
    return { tone: null, text: copy?.state === 'installed' ? 'Installed, being checked' : looking }
  }
  const why = whyNotRunning(engine)
  if (why) return { tone: 'attention', text: open ? 'Does not start' : why }
  if (copy?.state === 'failed' && engine.set_up_step === 'install') {
    const failed = open
      ? 'Could not be installed'
      : sentences('Could not be installed', copy.reason)
    return { tone: 'attention', text: thenStarts(failed, engine, open) }
  }
  return { tone: null, text: thenStarts('Not installed', engine, open) }
}

function untested(engine: EngineSnapshot, open: boolean): RowStatus {
  const { last_test: last, title } = engine
  const attention = (text: string): RowStatus => ({ tone: 'attention', text })
  if (engine.switched_off) return OFF
  if (engine.test_refusal) return attention(engine.test_refusal)
  if (last?.refused) {
    const refused = 'The safety test could not start'
    return attention(open ? refused : sentences(refused, thenAgain(last.message, engine)))
  }
  if (changedSinceTest(engine)) return attention('Changed since its safety test')
  if (last && engine.test_note) {
    return attention(sentences(`${title} did not answer its safety test`, 'Test another model'))
  }
  if (last) {
    return attention(
      engine.set_up_step === 'test' && !open
        ? thenAgain(last.message, engine)
        : 'Has not passed the safety test yet'
    )
  }
  const signedIn = engine.signed_in === true ? 'Signed in' : 'Sign-in not known'
  return attention(thenStarts(`${signedIn}, not set up yet`, engine, open))
}

function signedOut(engine: EngineSnapshot, open: boolean): RowStatus {
  if (engine.signing_in) return { tone: 'attention', text: 'Waiting for you to sign in' }
  if (engine.checking) return { tone: null, text: 'Checking its sign-in' }
  return { tone: 'attention', text: thenStarts('Not signed in', engine, open) }
}

/**
 * An engine's line, and whether it belongs among the providers set up on this machine.
 * The line says what a press of Set up starts and spends. While the row is `open` its button
 * only closes it, so the card's own buttons say that and why a step stopped.
 */
export function engineStatus(
  engine: EngineSnapshot,
  open = false
): {
  status: RowStatus
  action: RowAction
  featured: boolean
} {
  const state = engineRowState(engine)
  const chats = CHAT_ENGINES.has(engine.kind)
  const featured = state !== 'unavailable' && state !== 'not_installed'
  const signedIn = engine.signed_in === true ? 'Signed in' : 'Sign-in not known'
  const setUp = (status: RowStatus) => ({ status, action: 'Set up' as const, featured })
  const manage = (status: RowStatus) => ({ status, action: 'Manage' as const, featured })
  switch (state) {
    case 'loading':
      return manage({ tone: null, text: 'Checking' })
    case 'unavailable':
      return manage({ tone: null, text: 'Not available here' })
    case 'not_installed':
      return setUp(notInstalled(engine, open))
    case 'error':
      return setUp({
        tone: 'attention',
        text: engine.needs_update ? 'Needs an update' : 'Needs attention',
      })
    case 'signed_out':
      return setUp(signedOut(engine, open))
    case 'cannot_confine':
      return manage({ tone: 'attention', text: 'Did not pass the safety test' })
    case 'untested':
      if (!chats) return manage({ tone: null, text: withAccount(signedIn, engine.account) })
      if (engine.retesting) return manage({ tone: null, text: 'Testing after an update' })
      if (engine.testing || engine.test_waiting) {
        return manage({ tone: null, text: 'Checking safety' })
      }
      if (engine.checking) return setUp({ tone: null, text: 'Being checked' })
      return setUp(untested(engine, open))
    case 'ready':
      if (engine.switched_off) return setUp(OFF)
      if (engine.changed_since_test) {
        return setUp({ tone: 'attention', text: 'Changed since its safety test' })
      }
      if (!chats) return manage({ tone: null, text: withAccount(signedIn, engine.account) })
      return manage({ tone: 'ready', text: withAccount('Ready', engine.account) })
  }
}

export function chatGptStatus(
  state: ChatGptPanelState,
  status: ChatGptStatus | undefined
): { status: RowStatus; action: RowAction } {
  switch (state) {
    case 'signed_in':
      return {
        status: { tone: 'ready', text: withAccount('Signed in', status?.email) },
        action: 'Manage',
      }
    case 'waiting':
      return { status: { tone: null, text: 'Signing in…' }, action: 'Set up' }
    case 'loading':
      return { status: { tone: null, text: 'Checking' }, action: 'Set up' }
    case 'unavailable':
      return { status: { tone: 'attention', text: 'Could not be checked' }, action: 'Set up' }
    default:
      return { status: { tone: null, text: 'Not signed in' }, action: 'Set up' }
  }
}

export function modelsStatus(models: AgentModel[] | undefined): {
  status: RowStatus
  action: RowAction
} {
  if (!models) return { status: { tone: null, text: 'Checking' }, action: 'Manage' }
  if (models.length === 0) return { status: { tone: null, text: 'None yet' }, action: 'Set up' }
  const count = models.length === 1 ? '1 model' : `${models.length} models`
  const fallback = models.find((model) => model.is_default)
  return {
    status: {
      tone: models.some((model) => model.enabled) ? 'ready' : null,
      text: fallback ? `${count} · ${fallback.display_name} by default` : count,
    },
    action: 'Manage',
  }
}

/** The Telegram chat app's line: the account it is paired with, or what pairing needs. */
export function telegramStatus(listing: ChannelListing | undefined, failed: boolean): RowStatus {
  if (failed) return { tone: 'attention', text: 'Could not read the chat apps' }
  if (!listing) return { tone: null, text: 'Checking' }
  const paired = listing.channels.find((channel) => channel.kind === 'telegram')
  if (paired && !paired.enabled) return { tone: 'attention', text: `Paused · ${paired.label}` }
  if (paired) return { tone: 'ready', text: `Paired · ${paired.label}` }
  if (!listing.telegram.running)
    return { tone: 'attention', text: "Not paired · Start OpenAlgo's Telegram bot first" }
  return { tone: null, text: 'Not paired' }
}

/** The WhatsApp chat app's line: whether it is on, or what turning it on needs. */
export function whatsappStatus(listing: ChannelListing | undefined, failed: boolean): RowStatus {
  if (failed) return { tone: 'attention', text: 'Could not read the chat apps' }
  if (!listing) return { tone: null, text: 'Checking' }
  const { linked, yours, running } = listing.whatsapp
  const paired = listing.channels.find((channel) => channel.kind === 'whatsapp')
  if (paired && yours) {
    if (!paired.enabled) return { tone: 'attention', text: `Paused · ${paired.label}` }
    return running
      ? { tone: 'ready', text: `On · ${paired.label}` }
      : { tone: 'attention', text: "On · OpenAlgo's WhatsApp bot is stopped" }
  }
  if (!linked) return { tone: null, text: 'Off · Link WhatsApp first' }
  if (!yours) return { tone: null, text: 'Off · Linked by another user' }
  return { tone: null, text: 'Off' }
}

/** A Slack or Discord chat app's line: connected and paired, or what it needs next. */
export function chatAppStatus(
  kind: ChatAppKind,
  listing: ChannelListing | undefined,
  failed: boolean
): RowStatus {
  if (failed) return { tone: 'attention', text: 'Could not read the chat apps' }
  if (!listing) return { tone: null, text: 'Checking' }
  const app = listing[kind]
  if (app.tokens === 'unreadable') return { tone: 'attention', text: 'Connect again' }
  if (app.tokens === 'partial' || (app.tokens === 'missing' && app.running)) {
    return { tone: 'attention', text: 'Not fully disconnected' }
  }
  if (app.tokens !== 'set') return { tone: null, text: 'Not connected' }
  if (app.problem) return { tone: 'attention', text: `Not connected · ${app.problem}` }
  if (!app.running) return { tone: 'attention', text: 'Not connected' }
  const paired = listing.channels.find((channel) => channel.kind === kind)
  if (paired && !paired.enabled) return { tone: 'attention', text: `Paused · ${paired.label}` }
  if (paired) return { tone: 'ready', text: `Paired · ${paired.label}` }
  return { tone: null, text: 'Connected · Not paired' }
}

/** `analyzeMode` is null while the platform's mode is unknown. */
export function tradingStatus(enabled: boolean, analyzeMode: boolean | null): RowStatus {
  if (!enabled) return { tone: null, text: 'Off' }
  if (analyzeMode === false)
    return { tone: 'attention', text: 'On · Live: approved orders reach your broker' }
  if (analyzeMode === true)
    return { tone: 'ready', text: 'On · Analyzer mode: orders stay in the sandbox' }
  return { tone: 'ready', text: 'On' }
}

export function voiceStatus(config: VoiceConfig | undefined): {
  status: RowStatus
  action: RowAction
} {
  if (!config) return { status: { tone: null, text: 'Checking' }, action: 'Set up' }
  if (!config.voice_enabled) return { status: { tone: null, text: 'Off' }, action: 'Set up' }
  if (!config.key.has_value) {
    return { status: { tone: 'attention', text: 'Needs an OpenAI key' }, action: 'Set up' }
  }
  return { status: { tone: 'ready', text: 'On' }, action: 'Manage' }
}

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })

/**
 * The monthly spend limit's line.
 *
 * @param limit - The stored limit in dollars; zero is no limit.
 * @param spent - This month's metered spend, or undefined before it is read.
 */
export function spendStatus(limit: number, spent: number | undefined): RowStatus {
  if (limit <= 0) {
    return {
      tone: null,
      text: spent === undefined ? 'Off' : `Off. ${usd.format(spent)} spent this month`,
    }
  }
  if (spent === undefined) return { tone: null, text: `${usd.format(limit)} a month` }
  return {
    tone: spent >= limit ? 'attention' : 'ready',
    text: `${usd.format(spent)} of ${usd.format(limit)} this month`,
  }
}

/** The models that can answer for an engine: switched on, and not an engine themselves. */
export function backupChoices(models: AgentModel[] | undefined): AgentModel[] {
  return (models ?? []).filter((model) => model.enabled && !isEngineModel(model))
}

/** `chosen` is the stored row id; 0 is off. */
export function backupStatus(chosen: number, models: AgentModel[] | undefined): RowStatus {
  if (chosen === 0) return { tone: null, text: 'Off' }
  if (!models) return { tone: null, text: 'Checking' }
  const model = backupChoices(models).find((row) => row.id === chosen)
  return model
    ? { tone: 'ready', text: model.display_name }
    : { tone: 'attention', text: 'Its model is gone or switched off' }
}

export function webSearchStatus(config: WebSearchConfig | undefined): RowStatus {
  if (!config) return { tone: null, text: 'Checking' }
  const chosen = providerOf(config, config.provider)
  const name =
    chosen?.result_kind === 'answer' && chosen.ready ? chosen.label : linkProviderLabel(config)
  return { tone: 'ready', text: config.fetch_ready ? `${name} · Reads whole pages` : name }
}

/** The keyed link providers, in the order the agent turns to them. */
const LINK_ORDER: readonly WebSearchProviderId[] = [
  'tavily',
  'exa',
  'firecrawl',
  'tinyfish',
  'serpapi',
  'searchapi',
]

/** The research providers, in the order the agent turns to them. */
const RESEARCH_ORDER: readonly WebSearchProviderId[] = ['perplexity', 'exa']

interface RoutingState {
  text: string
  warn: boolean
}

function providerOf(config: WebSearchConfig, id: WebSearchProviderId) {
  return config.providers.find((entry) => entry.id === id)
}

/** The first provider with a key, the chosen one before the others. */
function firstReady(config: WebSearchConfig, order: readonly WebSearchProviderId[]) {
  return [...order]
    .sort((a, b) => Number(b === config.provider) - Number(a === config.provider))
    .map((id) => providerOf(config, id))
    .find((entry) => entry?.ready)
}

/** Who answers a link search first. DuckDuckGo answers only when no key is stored. */
function linkProviderLabel(config: WebSearchConfig): string {
  return firstReady(config, LINK_ORDER)?.label ?? 'DuckDuckGo'
}

/** What the saved configuration does with a link search, naming who answers it. */
export function searchRoutingState(config: WebSearchConfig): RoutingState {
  const chosen = providerOf(config, config.provider)
  const answers = linkProviderLabel(config)
  if (chosen?.needs_key && !chosen.ready) {
    return {
      text: `${chosen.label} is selected but no ${chosen.label} key is stored, so link searches run on ${answers}.`,
      warn: true,
    }
  }
  if (answers === 'DuckDuckGo') {
    return { text: 'Link searches run on DuckDuckGo, which needs no key.', warn: false }
  }
  if (chosen?.needs_key === false) {
    return {
      text: `Link searches run on ${answers}, because its key is stored. DuckDuckGo answers when no key does.`,
      warn: false,
    }
  }
  return { text: `Link searches run on ${answers}.`, warn: false }
}

/** Who answers a question that wants a written answer with its sources. */
export function researchRoutingState(config: WebSearchConfig): RoutingState {
  const first = firstReady(config, RESEARCH_ORDER)
  return first
    ? { text: `Questions are answered with their sources by ${first.label}.`, warn: false }
    : {
        text: 'A written answer with its sources needs an Exa or Perplexity key.',
        warn: false,
      }
}

/**
 * What the saved configuration does when the agent opens a page.
 *
 * With no key and the direct read off, an install is told plainly that pages
 * cannot be read, and what to do about it. Without this the agent just reports
 * it, and the operator learns it from a chat answer.
 */
export function fetchRoutingState(config: WebSearchConfig): RoutingState {
  const label = (id: string) => config.providers.find((entry) => entry.id === id)?.label ?? id
  const keyed = config.providers.filter((entry) => entry.fetch && entry.ready)
  if (keyed.length === 0) {
    return config.fetch_direct
      ? {
          text:
            'Pages are read from this server. A page that needs a browser to show its text ' +
            'reads better with an Exa, Firecrawl or TinyFish key, which is then tried first.',
          warn: false,
        }
      : {
          text:
            'The agent cannot open pages: there is no Exa, Firecrawl or TinyFish key and reading ' +
            'from this server is off. Until one is set it can search but only read the short extracts.',
          warn: true,
        }
  }
  const chosen = config.providers.find((entry) => entry.id === config.fetch_provider)
  const first = chosen?.ready ? chosen.id : (keyed[0]?.id ?? '')
  const fallback = config.fetch_direct ? ', then from this server if that fails' : ''
  if (chosen && !chosen.ready) {
    return {
      text:
        `${chosen.label} is chosen for opening pages but has no key, so ` +
        `${label(first)} is used instead${fallback}.`,
      warn: false,
    }
  }
  return { text: `Pages are opened with ${label(first)}${fallback}.`, warn: false }
}

/** Who takes over each job of a provider once its key is removed. */
export function withoutKey(config: WebSearchConfig, removed: WebSearchProvider): string {
  const after = {
    ...config,
    providers: config.providers.map((entry) =>
      entry.id === removed.id ? { ...entry, has_api_key: false, ready: false } : entry
    ),
  }
  return [
    removed.result_kind === 'links' ? searchRoutingState(after) : null,
    removed.fetch ? fetchRoutingState(after) : null,
    removed.research ? researchRoutingState(after) : null,
  ]
    .flatMap((state) => (state ? [state.text] : []))
    .join(' ')
}

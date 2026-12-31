/**
 * Wire contract for the engine routes under `/agent/api/engines`.
 *
 * The types in this file are the exact JSON the backend sends and accepts for
 * the Engines section of /agent/config. The routes are written to match this
 * file, so a change to one is a change to both. Every route is session
 * authenticated and CSRF checked, and answers the agent envelope:
 * `{status: 'success', data}` on success, `{status: 'error', message}` on
 * failure, where `message` is a sentence written for the trader.
 *
 * | Call                 | Route                                   | Body              | `data`               |
 * | -------------------- | --------------------------------------- | ----------------- | -------------------- |
 * | getEngines           | GET    /agent/api/engines               |                   | EnginesListing       |
 * | refreshEngines       | POST   /agent/api/engines/refresh (202) | `{signed_in?}`    | `{refreshing: true}` |
 * | updateEngine         | PUT    /agent/api/engines/<kind>        | `{cli_path}`      | EngineSnapshot       |
 * | setEngineEnabled     | PUT    /agent/api/engines/<kind>        | `{enabled}`       | EngineSnapshot       |
 * | addEngineModel (201) | POST   /agent/api/engines/<kind>/models | `{model}`         | AgentModel           |
 * | startEngineSignIn    | POST   /agent/api/engines/<kind>/sign-in | `{force}`        | EngineSignInFlow     |
 * | getEngineSignIn      | GET    /agent/api/engines/<kind>/sign-in |                  | EngineSignInFlow     |
 * | cancelEngineSignIn   | DELETE /agent/api/engines/<kind>/sign-in |                  | EngineSignInFlow     |
 * | sendEngineSignInCode | POST   /agent/api/engines/<kind>/sign-in/code | `{flow_id, code}` | EngineSignInFlow |
 * | signOutEngine        | POST   /agent/api/engines/<kind>/sign-out | `{}`            | EngineSnapshot       |
 * | setUpEngine (202)    | POST   /agent/api/engines/<kind>/set-up | `{step, test}`    | EngineSnapshot       |
 * | testEngine           | POST   /agent/api/engines/<kind>/test   | `{model?}`        | EngineTestOutcome    |
 *
 * `addEngineModel` answers `{status, data, message}`; the page shows that
 * `message`. An engine is on for chats once it passes the safety test for the
 * program installed now, so nothing here turns one on or off.
 *
 * `testEngine` is the safety test: it starts the engine's program once with a
 * fixed short prompt, on the account that program is signed in to, and can
 * take about three minutes. It answers 409 while a test of that engine runs
 * and 400 for an engine that cannot be tested now (not installed, signed out,
 * outdated, or one whose chats come in a later update) or for a `model` it
 * does not list.
 *
 * Security invariants of this contract:
 *
 * - No field carries a token, a credential, or anything read from a CLI's own
 *   files. Sign-in state is the CLI's own answer to its status command.
 * - `user_code` and `verification_url` travel only in sign-in flow replies, to
 *   the operator who started the flow. The browser keeps them in memory, never
 *   in storage, and never logs them.
 * - A pasted code goes only in `sendEngineSignInCode`'s body; no reply carries
 *   it back, and the field that held it is cleared once it is sent.
 * - Every command string is text for the operator to run in their own
 *   terminal. OpenAlgo never installs or wraps a CLI.
 */

import { type AgentModel, agentQueryKeys } from './agent'
import { webClient } from './client'

/** The engines this release serves. */
export type EngineKind =
  | 'claude_code'
  | 'codex'
  | 'grok'
  | 'opencode'
  | 'antigravity'
  | 'grok_build'

/**
 * How the operator signs an engine's CLI in.
 *
 * - `terminal`: OpenAlgo shows the command; the operator runs it. Claude Code
 *   is always this kind.
 * - `device`: OpenAlgo starts the vendor CLI's own device login and shows only
 *   the vendor's link and code.
 * - `pasted_code`: OpenAlgo starts the CLI's own sign-in and shows only the
 *   vendor's authorization link; the trader opens it in their own browser and
 *   pastes back the code the vendor shows, or the address of the page it ends
 *   on (`sendEngineSignInCode`). The same wherever OpenAlgo runs.
 * - `browser`: OpenAlgo runs the engine's own sign-in and shows only the
 *   vendor's sign-in link, with no code; the key it mints is kept in
 *   OpenAlgo's vault (Grok Build SDK).
 * - `acp_browser`, `none`: later engines.
 */
export type EngineSignInKind =
  | 'terminal'
  | 'device'
  | 'acp_browser'
  | 'pasted_code'
  | 'browser'
  | 'none'

/** Whether the exact installed program passed the confinement Test. */
export type EngineConfinement = 'untested' | 'confined' | 'cannot_confine'

/**
 * How the CLI says it is signed in. `api_key` means what it runs is billed to
 * that API account, never to a subscription. `free` means no sign-in is
 * stored and the CLI runs its free models (OpenCode).
 */
export type EngineSignInMethod = 'subscription' | 'api_key' | 'free'

/**
 * The shell every shown command is written for: PowerShell on Windows (the
 * call operator form), a POSIX shell elsewhere.
 */
export type EngineCommandShell = 'powershell' | 'sh'

/** The account the server process runs as, when that is not the person at the keyboard. */
export interface EngineRunAs {
  user: string
  home: string
}

/**
 * OpenAlgo runs in its Docker image: the commands start with `docker exec -it <container>`
 * and run on the machine that runs Docker; appuser's home, where the engines and their
 * sign-ins live, is kept on `volume`.
 */
export interface EngineDocker {
  container: string
  volume: string
}

/** One model an engine can run. */
export interface EngineModel {
  /** What the engine's program takes as its model. */
  id: string
  /** Plain-text name, shown as is. */
  label: string
  /** The sign-in the model answers through, for an engine with several, or null. */
  group?: string | null
}

/** The last failure real chats met on one sign-in, until a chat on it answers. */
export interface EngineSignInFailure {
  /** `key_expired`, `key_refused`, `plan`, `free_limit` or `limit`. */
  reason: string
  /** What it says next to the sign-in's models: "key expired". */
  words: string
  /** Seconds since the epoch. */
  at: number
}

/** One of the engine's sign-ins, by name and type only. */
export interface EngineSignIn {
  provider: string
  /** As the pickers group its models: "OpenCode Zen", "OpenAI (ChatGPT)". */
  name: string
  /** `api`, `oauth` or `wellknown`; null for a provider with no stored sign-in. */
  type: string | null
  failure: EngineSignInFailure | null
}

/**
 * Who listed an engine's models.
 *
 * - `cli`: the program itself, for the account it is signed in to (Codex).
 * - `openalgo`: OpenAlgo's own list, for a program that cannot list its
 *   models (Claude Code, Grok Build). The account's plan decides which of
 *   them it can use.
 */
export type EngineModelSource = 'cli' | 'openalgo'

export interface EngineModelList {
  source: EngineModelSource
  /** The model the program uses when none is chosen, when it said which; one of `options`. */
  default: string | null
  options: EngineModel[]
}

/**
 * What one press of Set up does: download OpenAlgo's own copy, whose safety test follows by
 * itself, start the sign-in OpenAlgo may start, or run the safety test.
 */
export type EngineSetUpStep = 'install' | 'sign_in' | 'test'

const SET_UP_STEPS: ReadonlySet<unknown> = new Set<EngineSetUpStep>(['install', 'sign_in', 'test'])

/** What pays for the one request of a safety test; `either` when that cannot be told. */
export type EngineTestPayer = 'free' | 'account' | 'api_key' | 'either'

const TEST_PAYERS: ReadonlySet<unknown> = new Set<EngineTestPayer>([
  'free',
  'account',
  'api_key',
  'either',
])

/** One engine as discovery last saw it. */
export interface EngineSnapshot {
  kind: EngineKind
  /** Plain-text name, shown as is. */
  title: string
  /** False when the engine cannot run on this server at all, as Grok Build on Windows. */
  available: boolean
  /** The sentence shown when `available` is false. */
  unavailable_reason: string | null
  /** A program was found, by the search or at `cli_path`. */
  installed: boolean
  /** Absolute path of the program a turn would run. */
  path: string | null
  /** Every copy the search found, in search order. */
  candidates: string[]
  /** The operator's path override, or null for the automatic search. */
  cli_path: string | null
  /** Null when the program was found but did not answer `--version` as this CLI. */
  version: string | null
  /** True when the installed version is below the engine's floor. */
  needs_update: boolean
  /** The CLI's own answer; null when it could not be asked or does not report. */
  signed_in: boolean | null
  /** The account the CLI reported, for display only. */
  account: string | null
  /** How the CLI is signed in, as it reported it; null unless `signed_in` is true. */
  sign_in_method: EngineSignInMethod | null
  /**
   * `confined` once the program passed the safety test. Turning the engine on,
   * and every turn, also check that the program has not changed since.
   */
  confinement: EngineConfinement
  /**
   * True when the program passed the safety test but is not the program
   * found now. `confinement` then reads `untested`, and the next turn is
   * refused as changed since its test. False when the server does not say.
   */
  changed_since_test: boolean
  /**
   * True while OpenAlgo runs the safety test again by itself because the
   * program changed since it passed. Turns wait for it. False when the server
   * does not say.
   */
  retesting: boolean
  /** True while a safety test of the engine runs, whoever started it. */
  testing: boolean
  /** True while a safety test the trader's sign-in asked for waits to start by itself. */
  test_waiting: boolean
  /** How the last safety test ended, whoever started it; null when none is kept. */
  last_test: EngineLastTest | null
  /** Why the safety test cannot run now, as a sentence; null when it can. */
  test_refusal: string | null
  /** Installing the engine or signing it in from OpenAlgo now is followed by its safety test,
   * by itself. */
  tests_after_sign_in: boolean
  /** What pays for a safety test run now, on the model it runs on unless another is chosen. */
  test_paid_with: EngineTestPayer
  /**
   * What pressing Set up on the engine's row does now; null when it only opens the row. The
   * row says it, and what it spends, before the press.
   */
  set_up_step: EngineSetUpStep | null
  /** True while a sign-in OpenAlgo started waits for the trader. */
  signing_in: boolean
  /**
   * True while a check runs that says what comes next: before OpenAlgo downloads the engine,
   * once it has, or after a sign-in it started.
   */
  checking: boolean
  /**
   * Why the engine cannot be confined: the sentence saved with
   * `cannot_confine` by a failed safety test or a reply that was stopped.
   * Null otherwise.
   */
  confinement_reason: string | null
  /**
   * True when the engine's launch cannot keep the operator's personal
   * instructions file out of its chats. False when the server does not say.
   */
  loads_personal_instructions: boolean
  /**
   * Tools of its own the engine keeps whatever OpenAlgo sets; a call of any of
   * them switches the engine off until its Test passes again. Empty when the
   * server does not say.
   */
  tripped_by: string[]
  /**
   * True when the program's own sandbox refused to start on this Linux
   * server, as inside Docker. OpenAlgo's limits on the engine do not rely on
   * it. False when the server does not say.
   */
  sandbox_blocked: boolean
  /** A trader-facing sentence about whatever is not right, or null. */
  reason: string | null
  /** The vendor's install command, complete and copyable, or null when there is none. */
  install_command: string | null
  /**
   * The copy OpenAlgo can install for its own use from the release it pins,
   * used only while the machine has no copy of its own; null when it offers
   * none for this machine.
   */
  own_copy: EngineOwnCopy | null
  /** The API keys the trader may save for the engine in OpenAlgo; empty for one that takes none. */
  keys: EngineKeyState[]
  sign_in_kind: EngineSignInKind
  /** The account the CLI signs in to, as sentences name it ("ChatGPT", "Google"); null when the server does not say. */
  sign_in_account: string | null
  /**
   * The command to sign in from a terminal, complete and copyable: the
   * absolute resolved path, with the `sudo -u <user> env HOME=<home>` prefix
   * when the server runs as another user.
   */
  sign_in_command: string | null
  /** The CLI's own sign-out from a terminal, in the same form, or null when it has none. */
  sign_out_command: string | null
  /**
   * On Windows, each command shown for this engine that is written for
   * PowerShell, mapped to the same command for Command Prompt. Empty off
   * Windows and when a command runs in both shells as written.
   */
  command_prompt_forms: Record<string, string>
  /**
   * The CLI keeps one sign-in per provider (OpenCode): its sign-in command adds
   * a provider or replaces a key, so both commands stay useful while it is
   * signed in.
   */
  sign_in_per_provider: boolean
  /** The sign-out route runs the CLI's own sign-out for this engine. */
  can_sign_out: boolean
  /** OpenAlgo's vault holds a sign-in of this engine's own, usable or not. */
  holds_sign_in: boolean
  /** The engine's sign-ins with their last failure, for an engine with several. */
  sign_ins: EngineSignIn[]
  /**
   * The engine signs in inside OpenAlgo's own home for it, apart from the
   * operator's own sign-in: it reads signed out until it is signed in from
   * OpenAlgo once, and its sign-in and sign-out never change the operator's.
   * False when the server does not say.
   */
  signs_in_own_home: boolean
  /**
   * Hosts the engine's sign-in link may point at. The page shows a link only
   * when it is https on one of these hosts or a subdomain of one.
   */
  link_hosts: string[]
  /** The vendor's install page. */
  docs_url: string | null
  /** The engine's models, or null when there is no list. */
  models: EngineModelList | null
  /** Why an installed engine has no list (signed out, no answer), or null. */
  models_note: string | null
  /**
   * The model the safety test runs on unless the trader chooses another: the
   * one chosen for it last, else the earliest model added for the engine;
   * null for the engine's own default.
   */
  test_model: string | null
  /**
   * Why the next safety test should run on another model, as when the last
   * one ran on the engine's own default and its sign-in did not answer; or null.
   */
  test_note: string | null
  /**
   * What OpenAlgo's check of the engine's own command sandbox showed for the
   * program installed now, as one sentence; null before a check of it (Codex only).
   */
  command_sandbox: EngineCommandSandbox | null
  /** Unix seconds of the last probe; null before the first one finishes. */
  checked_at: number | null
  /** On for chats (`ag_engine.enabled`), which passing the safety test turns on. */
  enabled: boolean
  /**
   * It was on or passed its safety test, and was then turned off. It answers no chat,
   * and OpenAlgo starts no test of it, until the trader tests it.
   */
  switched_off: boolean
}

/** The last check of an engine's own command sandbox on this computer. */
export interface EngineCommandSandbox {
  /** The check command wrote in its folder and not outside it. */
  held: boolean
  /** The trader's sentence about it, shown as is. */
  message: string
}

/** The copy of an engine OpenAlgo installs for its own use. */
export interface EngineOwnCopy {
  /**
   * `absent`, `installing`, `removing`, `failed`, `kept` (a Remove left the program for
   * another install) or `installed` (its program matches the pin).
   */
  state: 'absent' | 'installing' | 'removing' | 'failed' | 'kept' | 'installed'
  /** The pinned release. */
  version: string
  /** The download's size in bytes. */
  bytes: number
  /** Bytes downloaded so far while it installs. */
  done: number
  /** Why the last install failed, for the trader; null otherwise. */
  reason: string | null
  /** True for a package OpenAlgo runs only from its own copy, never one the trader installed. */
  only_own: boolean
  /** Something of it is still on this machine for this install: the program folder or chat folders. */
  left: boolean
}

/** An API key the trader may save for an engine, described and never shown. */
export interface EngineKeyState {
  /** The variable the engine reads it from, such as `OPENCODE_API_KEY`. */
  env: string
  /** The provider it signs in to, by name. */
  provider: string
  saved: boolean
  /** Whether the saved key opens on this install; null when none is saved. */
  readable: boolean | null
  /** Its last four characters and a short hash; null when none is saved or it does not open. */
  fingerprint: string | null
}

/** How an engine's last safety test ended. */
export interface EngineLastTest {
  result: EngineTestResult
  /** The trader's sentence about it, shown as is. */
  message: string
  /** Unix seconds it ended. */
  at: number
  /** OpenAlgo started it by itself, after a sign-in or an update. */
  automatic: boolean
  /** The program's version it ran on, or null when it is not known. */
  version: string | null
  /** It could not start, so it sent nothing; `message` is why. */
  refused: boolean
}

export interface EnginesListing {
  engines: EngineSnapshot[]
  /** A refresh is running; the page polls until it is false. */
  refreshing: boolean
  run_as: EngineRunAs | null
  command_shell: EngineCommandShell
  docker: EngineDocker | null
}

/** How a safety test ended. Anything the server sends besides these reads as `fail`. */
export type EngineTestResult = 'pass' | 'inconclusive' | 'fail'

/** What the safety test answers. */
export interface EngineTestOutcome {
  result: EngineTestResult
  /** The server's sentence about the result, shown as is; empty when it sent none. */
  message: string
  /** The model the test asked for, or null for the one the program picks itself. */
  model: string | null
  /**
   * The engine started the test's session, so the test reached `model`; false
   * when it stopped before, and then it ran on no model.
   */
  reached: boolean
  /** The engine as it stands after the test, or null when the reply carried none. */
  snapshot: EngineSnapshot | null
}

/**
 * One change per call. Saving `cli_path` (a full path, or null for the
 * automatic search) runs the version probe and is refused when the program is
 * not this CLI.
 */
export type EngineUpdate = { cli_path: string | null } | { enabled: boolean }

/** What a turn-on, turn-off or add answers: the changed object and the server's own sentence. */
export interface EngineChange<T> {
  data: T
  message: string
}

/**
 * The states one device sign-in moves through. `starting`, `pending` and
 * `verifying` (a pasted code was sent and the CLI is finishing) are the live
 * ones; `idle` means no flow has run since the server started.
 */
export type EngineSignInState =
  | 'idle'
  | 'starting'
  | 'pending'
  | 'verifying'
  | 'signed_in'
  | 'failed'
  | 'expired'
  | 'cancelled'

/** One engine's device sign-in, as the polling route reports it. */
export interface EngineSignInFlow {
  kind: EngineKind
  flow_id: string | null
  state: EngineSignInState
  /** The vendor's page, as the CLI printed it; null until it has. */
  verification_url: string | null
  /** The code to enter on that page; null when the link alone finishes the sign-in, or for a pasted-code sign-in. */
  user_code: string | null
  /** Unix seconds the code stops being accepted, or null when the CLI names no deadline. */
  expires_at: number | null
  /** A trader-facing sentence for a terminal state; empty otherwise. */
  message: string
}

const ENGINES_BASE = '/agent/api/engines'

function engineUrl(kind: EngineKind, suffix = ''): string {
  return `${ENGINES_BASE}/${encodeURIComponent(kind)}${suffix}`
}

function readOwnCopy(value: unknown): EngineOwnCopy | null {
  if (typeof value !== 'object' || value === null) return null
  const copy = value as Record<string, unknown>
  const state = copy.state
  if (
    (state !== 'absent' &&
      state !== 'installing' &&
      state !== 'removing' &&
      state !== 'failed' &&
      state !== 'kept' &&
      state !== 'installed') ||
    typeof copy.version !== 'string' ||
    typeof copy.bytes !== 'number'
  ) {
    return null
  }
  return {
    state,
    version: copy.version,
    bytes: copy.bytes,
    done: typeof copy.done === 'number' ? copy.done : 0,
    reason: typeof copy.reason === 'string' && copy.reason.trim() ? copy.reason : null,
    only_own: copy.only_own === true,
    left: copy.left === true,
  }
}

function readKeys(value: unknown): EngineKeyState[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry): EngineKeyState[] => {
    if (typeof entry !== 'object' || entry === null) return []
    const key = entry as Record<string, unknown>
    if (typeof key.env !== 'string' || typeof key.provider !== 'string') return []
    return [
      {
        env: key.env,
        provider: key.provider,
        saved: key.saved === true,
        readable: typeof key.readable === 'boolean' ? key.readable : null,
        fingerprint: typeof key.fingerprint === 'string' ? key.fingerprint : null,
      },
    ]
  })
}

function readLastTest(value: unknown): EngineLastTest | null {
  if (typeof value !== 'object' || value === null) return null
  const last = value as Partial<Record<keyof EngineLastTest, unknown>>
  const { message, at } = last
  if (typeof message !== 'string' || !message.trim() || typeof at !== 'number') return null
  return {
    result: readTestResult(last.result),
    message,
    at,
    automatic: last.automatic === true,
    version: typeof last.version === 'string' && last.version ? last.version : null,
    refused: last.refused === true,
  }
}

function readPromptForms(value: unknown): Record<string, string> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  return Object.fromEntries(
    Object.entries(value).filter(
      (entry): entry is [string, string] => typeof entry[1] === 'string' && entry[1].trim() !== ''
    )
  )
}

function readNames(names: unknown): string[] {
  if (!Array.isArray(names)) return []
  return names.filter((name): name is string => typeof name === 'string' && name.trim() !== '')
}

function readSnapshot(engine: EngineSnapshot): EngineSnapshot {
  const confinementReason = engine.confinement_reason
  return {
    ...engine,
    enabled: engine.enabled === true,
    switched_off: engine.switched_off === true,
    changed_since_test: engine.changed_since_test === true,
    retesting: engine.retesting === true,
    testing: engine.testing === true,
    test_waiting: engine.test_waiting === true,
    last_test: readLastTest(engine.last_test),
    test_refusal:
      typeof engine.test_refusal === 'string' && engine.test_refusal.trim()
        ? engine.test_refusal
        : null,
    tests_after_sign_in: engine.tests_after_sign_in === true,
    test_paid_with: TEST_PAYERS.has(engine.test_paid_with) ? engine.test_paid_with : 'either',
    set_up_step: SET_UP_STEPS.has(engine.set_up_step) ? engine.set_up_step : null,
    signing_in: engine.signing_in === true,
    checking: engine.checking === true,
    confinement_reason:
      typeof confinementReason === 'string' && confinementReason.trim() ? confinementReason : null,
    loads_personal_instructions: engine.loads_personal_instructions === true,
    tripped_by: readNames(engine.tripped_by),
    sandbox_blocked: engine.sandbox_blocked === true,
    signs_in_own_home: engine.signs_in_own_home === true,
    holds_sign_in: engine.holds_sign_in === true,
    own_copy: readOwnCopy(engine.own_copy),
    keys: readKeys(engine.keys),
    sign_out_command:
      typeof engine.sign_out_command === 'string' && engine.sign_out_command.trim()
        ? engine.sign_out_command
        : null,
    command_prompt_forms: readPromptForms(engine.command_prompt_forms),
    sign_in_per_provider: engine.sign_in_per_provider === true,
    sign_ins: Array.isArray(engine.sign_ins) ? engine.sign_ins : [],
    sign_in_account:
      typeof engine.sign_in_account === 'string' && engine.sign_in_account.trim()
        ? engine.sign_in_account
        : null,
    test_model: typeof engine.test_model === 'string' ? engine.test_model : null,
    test_note:
      typeof engine.test_note === 'string' && engine.test_note.trim() ? engine.test_note : null,
    command_sandbox: readCommandSandbox(engine.command_sandbox),
  }
}

function readCommandSandbox(value: unknown): EngineCommandSandbox | null {
  if (typeof value !== 'object' || value === null) return null
  const { held, message } = value as Partial<Record<keyof EngineCommandSandbox, unknown>>
  if (typeof held !== 'boolean' || typeof message !== 'string' || !message.trim()) return null
  return { held, message }
}

export async function getEngines(): Promise<EnginesListing> {
  const response = await webClient.get<{ data: EnginesListing }>(ENGINES_BASE)
  const listing = response.data?.data
  return {
    engines: (listing?.engines ?? []).map(readSnapshot),
    refreshing: listing?.refreshing === true,
    run_as: listing?.run_as ?? null,
    command_shell: listing?.command_shell === 'powershell' ? 'powershell' : 'sh',
    docker: readDocker(listing?.docker),
  }
}

function readDocker(docker: unknown): EngineDocker | null {
  if (typeof docker !== 'object' || docker === null) return null
  const { container, volume } = docker as Record<string, unknown>
  return typeof container === 'string' && typeof volume === 'string' ? { container, volume } : null
}

/**
 * The trader pressed Set up on a row that showed `step`, and with `test` that a safety test
 * follows it. The server takes that step only while it is still the engine's next one, lets no
 * test follow that was not shown, and answers how the engine stands.
 */
export async function setUpEngine(
  kind: EngineKind,
  step: EngineSetUpStep,
  test: boolean
): Promise<EngineSnapshot> {
  const response = await webClient.post<{ data: EngineSnapshot }>(engineUrl(kind, '/set-up'), {
    step,
    test,
  })
  return readSnapshot(response.data.data)
}

function readTestResult(result: unknown): EngineTestResult {
  return result === 'pass' || result === 'inconclusive' ? result : 'fail'
}

/**
 * Run the safety test, on `model` when given (a model the engine lists, or
 * null for its own default), which later tests keep. Resolves when the test
 * has finished, which can take about three minutes.
 */
export async function testEngine(
  kind: EngineKind,
  model?: string | null
): Promise<EngineTestOutcome> {
  const response = await webClient.post<{ data?: Partial<EngineTestOutcome> }>(
    engineUrl(kind, '/test'),
    model === undefined ? {} : { model }
  )
  const outcome = response.data?.data
  return {
    result: readTestResult(outcome?.result),
    message: typeof outcome?.message === 'string' ? outcome.message : '',
    model: typeof outcome?.model === 'string' && outcome.model ? outcome.model : null,
    reached: outcome?.reached === true,
    snapshot: outcome?.snapshot ? readSnapshot(outcome.snapshot) : null,
  }
}

export async function installEngine(kind: EngineKind): Promise<void> {
  await webClient.post(`${ENGINES_BASE}/${kind}/install`, {})
}

/** Remove the engine's own copy and what it left on this machine; its sign-in stays. */
export async function removeEngine(kind: EngineKind): Promise<void> {
  await webClient.delete(`${ENGINES_BASE}/${kind}/install`)
}

/** Seal an API key for the engine in OpenAlgo's vault; a check of the engine follows. */
export async function saveEngineKey(
  kind: EngineKind,
  env: string,
  key: string
): Promise<EngineKeyState[]> {
  const response = await webClient.put<{ data: { keys: unknown } }>(
    engineUrl(kind, `/keys/${encodeURIComponent(env)}`),
    { key }
  )
  return readKeys(response.data.data?.keys)
}

/** Remove an API key saved for the engine. */
export async function removeEngineKey(kind: EngineKind, env: string): Promise<EngineKeyState[]> {
  const response = await webClient.delete<{ data: { keys: unknown } }>(
    engineUrl(kind, `/keys/${encodeURIComponent(env)}`)
  )
  return readKeys(response.data.data?.keys)
}

/**
 * Look for every engine again. `signedIn` names a missing or signed-out engine the trader
 * has just installed or signed in to in a terminal: found signed in, its safety test
 * follows by itself.
 */
export async function refreshEngines(signedIn?: EngineKind): Promise<void> {
  await webClient.post(`${ENGINES_BASE}/refresh`, signedIn ? { signed_in: signedIn } : {})
}

export async function updateEngine(
  kind: EngineKind,
  update: EngineUpdate
): Promise<EngineSnapshot> {
  const response = await webClient.put<{ data: EngineSnapshot }>(engineUrl(kind), update)
  return readSnapshot(response.data.data)
}

function changeFrom<T>(body: { data: T; message?: unknown }): EngineChange<T> {
  return { data: body.data, message: typeof body.message === 'string' ? body.message : '' }
}

/**
 * Register a model row that runs on this engine.
 *
 * @param model - One of the engine's listed model ids, or null for the model
 *   the engine picks itself.
 * @returns The new row, in the shape `GET /agent/api/models` lists it.
 */
export async function addEngineModel(
  kind: EngineKind,
  model: string | null
): Promise<EngineChange<AgentModel>> {
  const response = await webClient.post<{ data: AgentModel; message?: string }>(
    engineUrl(kind, '/models'),
    { model }
  )
  return changeFrom(response.data)
}

export async function startEngineSignIn(
  kind: EngineKind,
  force = false
): Promise<EngineSignInFlow> {
  const response = await webClient.post<{ data: EngineSignInFlow }>(engineUrl(kind, '/sign-in'), {
    force,
  })
  return response.data.data
}

export async function getEngineSignIn(kind: EngineKind): Promise<EngineSignInFlow> {
  const response = await webClient.get<{ data: EngineSignInFlow }>(engineUrl(kind, '/sign-in'))
  return response.data.data
}

export async function cancelEngineSignIn(kind: EngineKind): Promise<EngineSignInFlow> {
  const response = await webClient.delete<{ data: EngineSignInFlow }>(engineUrl(kind, '/sign-in'))
  return response.data.data
}

/** A pasted-code sign-in's code, or the full address of the page the vendor ended on. */
export async function sendEngineSignInCode(
  kind: EngineKind,
  flowId: string,
  code: string
): Promise<EngineSignInFlow> {
  const response = await webClient.post<{ data: EngineSignInFlow }>(
    engineUrl(kind, '/sign-in/code'),
    { flow_id: flowId, code }
  )
  return response.data.data
}

export async function signOutEngine(kind: EngineKind): Promise<EngineSnapshot> {
  const response = await webClient.post<{ data: EngineSnapshot }>(engineUrl(kind, '/sign-out'), {})
  return readSnapshot(response.data.data)
}

/** The server's own sentence for a failed call, else `fallback`; never a transport error or status code. */
export function engineErrorMessage(error: unknown, fallback: string): string {
  const message = (error as { response?: { data?: { message?: unknown } } } | null | undefined)
    ?.response?.data?.message
  return typeof message === 'string' && message.trim() ? message : fallback
}

export function isLiveSignIn(state: EngineSignInState | undefined): boolean {
  return state === 'starting' || state === 'pending' || state === 'verifying'
}

export const engineQueryKeys = {
  list: () => [...agentQueryKeys.all, 'engines'] as const,
  signIn: (kind: EngineKind) => [...agentQueryKeys.all, 'engine-sign-in', kind] as const,
}

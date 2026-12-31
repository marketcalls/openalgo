import type { AgentModel } from '@/api/agent'
import type {
  EngineSignInFlow,
  EngineSnapshot,
  EnginesListing,
  EngineTestOutcome,
} from '@/api/agentEngines'

export function codexSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return {
    kind: 'codex',
    title: 'Codex',
    available: true,
    unavailable_reason: null,
    installed: true,
    path: '/home/trader/.npm-global/bin/codex',
    candidates: ['/home/trader/.npm-global/bin/codex'],
    cli_path: null,
    version: '0.150.0',
    needs_update: false,
    signed_in: true,
    account: null,
    sign_in_method: 'subscription',
    confinement: 'untested',
    changed_since_test: false,
    retesting: false,
    testing: false,
    test_waiting: false,
    last_test: null,
    test_refusal: null,
    tests_after_sign_in: false,
    test_paid_with: 'account',
    set_up_step: null,
    signing_in: false,
    checking: false,
    confinement_reason: null,
    loads_personal_instructions: false,
    tripped_by: [],
    sandbox_blocked: false,
    reason: null,
    install_command: 'npm install -g @openai/codex',
    sign_in_kind: 'device',
    sign_in_account: 'ChatGPT',
    sign_in_command: null,
    sign_out_command: null,
    sign_in_per_provider: false,
    can_sign_out: true,
    holds_sign_in: false,
    sign_ins: [],
    signs_in_own_home: false,
    own_copy: null,
    keys: [],
    link_hosts: ['auth.openai.com'],
    docs_url: 'https://developers.openai.com/codex/cli',
    command_prompt_forms: {},
    models: null,
    models_note: null,
    test_model: null,
    test_note: null,
    command_sandbox: null,
    checked_at: 1_800_000_000,
    enabled: false,
    switched_off: false,
    ...overrides,
  }
}

export function claudeSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'claude_code',
    title: 'Claude Code',
    path: '/home/trader/.local/bin/claude',
    candidates: ['/home/trader/.local/bin/claude'],
    version: '2.1.40',
    install_command: 'npm install -g @anthropic-ai/claude-code',
    sign_in_kind: 'terminal',
    sign_in_account: 'Claude',
    sign_in_command: '/home/trader/.local/bin/claude auth login',
    can_sign_out: false,
    holds_sign_in: false,
    link_hosts: [],
    docs_url: 'https://docs.claude.com/en/docs/claude-code/setup',
    ...overrides,
  })
}

export function opencodeSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'opencode',
    title: 'OpenCode',
    path: 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd',
    candidates: ['C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd'],
    version: '1.19.0',
    sign_in_method: 'free',
    test_paid_with: 'free',
    loads_personal_instructions: true,
    install_command: 'npm install -g opencode-ai',
    sign_in_kind: 'terminal',
    sign_in_account: 'OpenCode',
    sign_in_command: "& 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd' auth login",
    sign_out_command: "& 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd' auth logout",
    sign_in_per_provider: true,
    can_sign_out: false,
    holds_sign_in: false,
    link_hosts: [],
    docs_url: 'https://opencode.ai/docs/',
    ...overrides,
  })
}

export function antigravitySnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'antigravity',
    title: 'Antigravity',
    path: 'C:\\Users\\trader\\AppData\\Local\\agy\\bin\\agy.exe',
    candidates: ['C:\\Users\\trader\\AppData\\Local\\agy\\bin\\agy.exe'],
    version: '1.5.30',
    signed_in: false,
    account: null,
    sign_in_method: null,
    install_command: 'irm https://antigravity.google/cli/install.ps1 | iex',
    sign_in_kind: 'pasted_code',
    sign_in_account: 'Google',
    signs_in_own_home: true,
    sign_in_command:
      "& { $before0 = $env:USERPROFILE; $before1 = $env:AGY_CLI_DISABLE_AUTO_UPDATE; $before2 = $env:AGY_CLI_FORCE_FILE_TOKEN_STORAGE; try { $env:USERPROFILE = 'C:\\Users\\trader\\AppData\\Local\\OpenAlgo\\engines\\home-antigravity\\home'; $env:AGY_CLI_DISABLE_AUTO_UPDATE = 'true'; $env:AGY_CLI_FORCE_FILE_TOKEN_STORAGE = '1'; & 'C:\\Users\\trader\\AppData\\Local\\agy\\bin\\agy.exe' login } finally { $env:USERPROFILE = $before0; $env:AGY_CLI_DISABLE_AUTO_UPDATE = $before1; $env:AGY_CLI_FORCE_FILE_TOKEN_STORAGE = $before2 } }",
    can_sign_out: true,
    holds_sign_in: false,
    link_hosts: ['accounts.google.com'],
    docs_url: 'https://antigravity.google/docs/getting-started?tab=cli',
    tripped_by: ['list_resources', 'read_resource', 'manage_task'],
    ...overrides,
  })
}

export function grokSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'grok',
    title: 'Grok Build',
    sign_in_account: 'Grok',
    path: '/home/trader/.grok/bin/grok',
    candidates: ['/home/trader/.grok/bin/grok'],
    version: '1.4.0',
    install_command: 'curl -fsSL https://x.ai/cli/install.sh | bash',
    link_hosts: ['x.ai', 'grok.com'],
    docs_url: 'https://x.ai/cli',
    ...overrides,
  })
}

export function grokBuildSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'grok_build',
    title: 'Grok Build SDK',
    sign_in_kind: 'browser',
    sign_in_account: 'Grok Build',
    path: '/home/trader/.local/state/openalgo/engines/programs/grok_build/1.6.1/cursor_sdk/_vendor/bridge/bin/node',
    candidates: [],
    version: '1.6.1',
    install_command: null,
    signs_in_own_home: false,
    link_hosts: ['cursor.com'],
    docs_url: 'https://cursor.com/docs/sdk/python',
    ...overrides,
  })
}

export function listing(
  engines: EngineSnapshot[],
  overrides: Partial<EnginesListing> = {}
): EnginesListing {
  return {
    engines,
    refreshing: false,
    run_as: null,
    command_shell: 'sh',
    docker: null,
    ...overrides,
  }
}

/**
 * A model row as `GET /agent/api/models` lists it, an API model unless told
 * otherwise: tested and passed, with a key stored for its provider.
 */
export function modelRow(overrides: Partial<AgentModel> = {}): AgentModel {
  return {
    id: 1,
    provider_kind: 'openai',
    model_name: 'gpt-6.1-sol',
    display_name: 'GPT-6.1 Sol',
    base_url: null,
    enabled: true,
    is_default: false,
    supports_reasoning: false,
    default_reasoning_effort: 'off',
    supports_vision: false,
    tools_unreliable: false,
    last_tested_at: '2026-12-04T09:00:00+00:00',
    last_test_ok: true,
    last_test_error: null,
    has_api_key: true,
    api_key_fingerprint: '...wxyz sha256:0123456789ab',
    api_key_source: 'provider:openai',
    created_at: '2026-12-04T09:00:00+00:00',
    updated_at: '2026-12-04T09:00:00+00:00',
    ...overrides,
  }
}

/** An engine's model row: `<kind>/<model id>`, or `<kind>/default` for the model it picks itself. */
export function engineModelRow(
  kind: EngineSnapshot['kind'],
  title: string,
  overrides: Partial<AgentModel> = {}
): AgentModel {
  return modelRow({
    provider_kind: 'engine',
    model_name: `${kind}/default`,
    display_name: `${title}: its default model`,
    has_api_key: false,
    api_key_fingerprint: null,
    api_key_source: null,
    ...overrides,
  })
}

export function signInFlow(overrides: Partial<EngineSignInFlow> = {}): EngineSignInFlow {
  return {
    kind: 'codex',
    flow_id: 'flow-1',
    state: 'pending',
    verification_url: 'https://auth.openai.com/codex/device',
    user_code: 'ABCD-EFGH',
    expires_at: Date.now() / 1000 + 900,
    message: '',
    ...overrides,
  }
}

/** What the safety test answers: a pass that leaves the engine ready unless told otherwise. */
export function testOutcome(overrides: Partial<EngineTestOutcome> = {}): EngineTestOutcome {
  return {
    result: 'pass',
    message: 'Claude Code passed the safety test and is ready. Choose it in any chat.',
    model: null,
    reached: true,
    snapshot: claudeSnapshot({ confinement: 'confined' }),
    ...overrides,
  }
}

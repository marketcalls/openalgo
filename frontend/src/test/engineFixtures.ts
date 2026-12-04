import type { EngineSignInFlow, EngineSnapshot, EnginesListing } from '@/api/agentEngines'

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
    reason: null,
    install_command: 'npm install -g @openai/codex',
    sign_in_kind: 'device',
    sign_in_command: null,
    can_sign_out: true,
    link_hosts: ['auth.openai.com'],
    docs_url: 'https://developers.openai.com/codex/cli',
    models: null,
    models_note: null,
    checked_at: 1_800_000_000,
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
    sign_in_command: '/home/trader/.local/bin/claude auth login',
    can_sign_out: false,
    link_hosts: [],
    docs_url: 'https://docs.claude.com/en/docs/claude-code/setup',
    ...overrides,
  })
}

export function grokSnapshot(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return codexSnapshot({
    kind: 'grok',
    title: 'Grok Build',
    path: '/home/trader/.grok/bin/grok',
    candidates: ['/home/trader/.grok/bin/grok'],
    version: '1.4.0',
    install_command: 'curl -fsSL https://x.ai/cli/install.sh | bash',
    link_hosts: ['x.ai', 'grok.com'],
    docs_url: 'https://x.ai/cli',
    ...overrides,
  })
}

export function listing(
  engines: EngineSnapshot[],
  overrides: Partial<EnginesListing> = {}
): EnginesListing {
  return { engines, refreshing: false, run_as: null, command_shell: 'sh', ...overrides }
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

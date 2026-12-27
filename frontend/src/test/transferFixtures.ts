import type {
  TransferBotReview,
  TransferCountKind,
  TransferResult,
  TransferReview,
} from '@/api/agentTransfer'

const KINDS: TransferCountKind[] = ['facts', 'skills', 'routines', 'watches', 'calls', 'chats']

export function noCounts(): TransferBotReview['counts'] {
  return Object.fromEntries(
    KINDS.map((kind) => [kind, { added: 0, skipped: 0 }])
  ) as TransferBotReview['counts']
}

export function botReview(overrides: Partial<TransferBotReview> = {}): TransferBotReview {
  return {
    key: 'bot-1',
    name: 'Night watch',
    builtin: false,
    profile: {
      description: 'Watches the close',
      instructions: 'Flag gaps over 1 percent.',
      color: 'teal',
      face_color: null,
      shape: 'star',
      toolkits: null,
    },
    target: 'new',
    target_name: 'Night watch',
    targets: [{ value: 'new', label: 'A new bot' }],
    offers: [],
    fills: [],
    note_offers: [],
    note_takes: [],
    earlier: null,
    switches: {},
    counts: noCounts(),
    archive_lines: 0,
    renamed: [],
    notes: [],
    ...overrides,
  }
}

export function transferReview(overrides: Partial<TransferReview> = {}): TransferReview {
  return {
    kind: 'openalgo',
    label: 'openalgo-bot-night-watch-2026-12-11.zip',
    exported_at: '2026-12-11T09:00:00',
    openalgo_version: '2.0.4.3',
    imported_before: false,
    bots: [botReview()],
    packs: { added: [], skipped: [], renamed: [] },
    connectors: { added: [], offered: [] },
    settings: [],
    notes: [],
    nothing_new: false,
    blocked: null,
    ...overrides,
  }
}

export function transferResult(overrides: Partial<TransferResult> = {}): TransferResult {
  return {
    label: 'openalgo-bot-night-watch-2026-12-11.zip',
    imported_on: '2026-12-11',
    bots: [
      {
        key: 'bot-1',
        bot_id: 9,
        name: 'Night watch',
        new: true,
        counts: { facts: 0, skills: 0, routines: 0, watches: 0, calls: 0, chats: 0, archive: 0 },
        renamed: [],
      },
    ],
    packs: [],
    connectors: [],
    settings: [],
    notes: [],
    ...overrides,
  }
}

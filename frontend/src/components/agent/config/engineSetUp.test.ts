import { describe, expect, it } from 'vitest'
import type { EngineSnapshot } from '@/api/agentEngines'
import {
  antigravitySnapshot,
  claudeSnapshot,
  codexSnapshot,
  grokSnapshot,
  opencodeSnapshot,
} from '@/test/engineFixtures'
import { setUpLines } from './engineSetUp'

const MISSING = { installed: false, path: null, candidates: [], version: null, signed_in: null }
const OWN = {
  state: 'absent' as const,
  version: '2.5.1',
  bytes: 136_000_000,
  done: 0,
  reason: null,
}
const ENDED = {
  result: 'inconclusive' as const,
  message: 'It did not answer.',
  at: 1,
  automatic: true,
  version: null,
  refused: false,
}

function states(engine: EngineSnapshot): string {
  return (setUpLines(engine) ?? []).map((line) => line.state).join(' ')
}

describe('setUpLines', () => {
  const vectors: Array<[string, EngineSnapshot, string, [number, string]]> = [
    ['not installed', codexSnapshot(MISSING), 'now next next', [0, 'Not installed yet']],
    [
      'being installed',
      opencodeSnapshot({ ...MISSING, own_copy: { ...OWN, state: 'installing', done: 1 } }),
      'now next next',
      [0, 'Under way. It goes on when you close this page'],
    ],
    [
      'an install that failed',
      opencodeSnapshot({ ...MISSING, own_copy: { ...OWN, state: 'failed', reason: 'HTTP 503.' } }),
      'stopped next next',
      [0, 'It could not be installed'],
    ],
    [
      'installed and being checked',
      opencodeSnapshot({
        ...MISSING,
        checking: true,
        own_copy: { ...OWN, state: 'installed' },
      }),
      'now next next',
      [0, 'Installed, being checked'],
    ],
    [
      'looked for before a download',
      opencodeSnapshot({ ...MISSING, checking: true, own_copy: OWN }),
      'now next next',
      [0, 'Looking for it'],
    ],
    [
      'an own copy that does not start',
      opencodeSnapshot({ ...MISSING, own_copy: { ...OWN, state: 'installed' } }),
      'stopped next next',
      [0, 'It does not start'],
    ],
    [
      'a sign-in being checked',
      codexSnapshot({ signed_in: false, checking: true }),
      'done now next',
      [1, 'Being checked'],
    ],
    [
      'not installed, with a test that follows',
      opencodeSnapshot({ ...MISSING, own_copy: OWN, tests_after_sign_in: true }),
      'now next next',
      [2, 'Starts by itself after the steps above, with one short request'],
    ],
    [
      'not installed, before the Install of the card, which no test follows',
      opencodeSnapshot({
        ...MISSING,
        own_copy: OWN,
        tests_after_sign_in: true,
        set_up_step: 'install',
      }),
      'now next next',
      [2, 'Press Test after the steps above'],
    ],
    [
      'signed out, with a test that follows',
      antigravitySnapshot({ tests_after_sign_in: true }),
      'done now next',
      [2, 'Starts by itself once it is signed in, with one short request on that account'],
    ],
    [
      'signed out, with automatic tests off',
      claudeSnapshot({ signed_in: false }),
      'done now next',
      [2, 'Press Test once it is signed in'],
    ],
    [
      'signed out after it passed',
      codexSnapshot({ signed_in: false, confinement: 'confined' }),
      'done now done',
      [2, 'Passed'],
    ],
    [
      'in a sign-in',
      codexSnapshot({ signed_in: false, signing_in: true }),
      'done now next',
      [1, 'Waiting for you to sign in'],
    ],
    ['signed in', claudeSnapshot({ account: 'a@b.in' }), 'done done now', [1, 'As a@b.in']],
    [
      'on free models',
      opencodeSnapshot({ test_waiting: true }),
      'done done now',
      [1, 'Not needed for its free models'],
    ],
    [
      'about to be tested',
      claudeSnapshot({ test_waiting: true }),
      'done done now',
      [2, 'Starts by itself in a moment'],
    ],
    [
      'in its test',
      claudeSnapshot({ testing: true }),
      'done done now',
      [2, 'Running, usually for a minute or two'],
    ],
    [
      'a test that did not finish',
      claudeSnapshot({ last_test: ENDED }),
      'done done stopped',
      [2, 'It did not finish'],
    ],
    [
      'a test that could not start',
      claudeSnapshot({ last_test: { ...ENDED, refused: true } }),
      'done done stopped',
      [2, 'It could not start'],
    ],
  ]

  it.each(vectors)('says where each step stands: %s', (_name, engine, expected, [at, text]) => {
    expect(states(engine)).toBe(expected)
    expect(setUpLines(engine)?.[at]?.text).toBe(text)
  })

  it.each([
    ['ready', codexSnapshot({ confinement: 'confined', enabled: true })],
    ['failed', codexSnapshot({ confinement: 'cannot_confine' })],
    ['switched off', codexSnapshot({ switched_off: true })],
    ['changed since its test', codexSnapshot({ changed_since_test: true })],
    ['needing an update', codexSnapshot({ needs_update: true })],
    ['without chats yet', grokSnapshot({ signed_in: false })],
  ])('shows no steps for an engine %s', (_name, engine) => {
    expect(setUpLines(engine)).toBeNull()
  })
})

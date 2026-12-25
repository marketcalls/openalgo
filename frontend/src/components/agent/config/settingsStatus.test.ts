import { describe, expect, it } from 'vitest'
import type { AgentModel } from '@/api/agent'
import type { EngineSnapshot } from '@/api/agentEngines'
import {
  claudeSnapshot,
  codexSnapshot,
  grokSnapshot,
  opencodeSnapshot,
} from '@/test/engineFixtures'
import { engineStatus, modelsStatus, type RowStatus, tradingStatus } from './settingsStatus'

function model(overrides: Partial<AgentModel>): AgentModel {
  return {
    display_name: 'GPT',
    enabled: true,
    is_default: false,
    ...overrides,
  } as AgentModel
}

const REFUSED = {
  result: 'inconclusive' as const,
  message: 'Both engine slots are busy.',
  at: 1,
  automatic: true,
  version: null,
  refused: true,
}

const UNFINISHED = {
  ...REFUSED,
  message: "OpenAlgo stopped while Claude Code's safety check ran, so it did not finish.",
  refused: false,
}

const MISSING = { installed: false, path: null, candidates: [], version: null }
const OWN = {
  state: 'absent' as const,
  version: '2.5.1',
  bytes: 135_743_753,
  done: 0,
  reason: null,
}

describe('engineStatus', () => {
  const vectors: Array<[string, EngineSnapshot, RowStatus, 'Set up' | 'Manage', boolean]> = [
    [
      'not installed folds under More providers',
      codexSnapshot({ installed: false, path: null, candidates: [], version: null }),
      { tone: null, text: 'Not installed' },
      'Set up',
      false,
    ],
    [
      'one Set up downloads, whose safety test follows',
      opencodeSnapshot({
        ...MISSING,
        own_copy: OWN,
        set_up_step: 'install',
        tests_after_sign_in: true,
      }),
      {
        tone: null,
        text: 'Not installed. Set up downloads OpenCode 2.5.1 (136 MB), then sends one short test request on its free models, or on the account or API key it is signed in with.',
      },
      'Set up',
      false,
    ],
    [
      'one Set up downloads, with automatic tests off',
      opencodeSnapshot({ ...MISSING, own_copy: OWN, set_up_step: 'install' }),
      { tone: null, text: 'Not installed. Set up downloads OpenCode 2.5.1 (136 MB).' },
      'Set up',
      false,
    ],
    [
      'one with its own Install button, as a heavy one has',
      opencodeSnapshot({ ...MISSING, own_copy: OWN }),
      { tone: null, text: 'Not installed' },
      'Set up',
      false,
    ],
    [
      'one being downloaded',
      opencodeSnapshot({
        ...MISSING,
        own_copy: { ...OWN, state: 'installing', done: 40_000_000 },
      }),
      { tone: null, text: 'Installing OpenCode 2.5.1: 40 of 136 MB' },
      'Set up',
      false,
    ],
    [
      'one whose download is being checked',
      opencodeSnapshot({ ...MISSING, own_copy: { ...OWN, state: 'installing', done: OWN.bytes } }),
      { tone: null, text: 'Installing OpenCode 2.5.1: checking the download' },
      'Set up',
      false,
    ],
    [
      'one just installed and being checked',
      opencodeSnapshot({
        ...MISSING,
        checking: true,
        own_copy: { ...OWN, state: 'installed' },
      }),
      { tone: null, text: 'Installed, being checked' },
      'Set up',
      false,
    ],
    [
      'one OpenAlgo looks for before it downloads it',
      opencodeSnapshot({ ...MISSING, checking: true, own_copy: OWN }),
      { tone: null, text: 'Looking for OpenCode on this machine' },
      'Set up',
      false,
    ],
    [
      'one whose own copy does not start',
      opencodeSnapshot({
        ...MISSING,
        own_copy: { ...OWN, state: 'installed' },
        reason: 'OpenAlgo installed OpenCode, but it does not start on this machine.',
      }),
      {
        tone: 'attention',
        text: 'OpenAlgo installed OpenCode, but it does not start on this machine.',
      },
      'Set up',
      false,
    ],
    [
      'one whose saved path is gone',
      codexSnapshot({
        ...MISSING,
        cli_path: '/gone/codex',
        reason: 'The path saved for Codex no longer points at a program.',
      }),
      { tone: 'attention', text: 'The path saved for Codex no longer points at a program.' },
      'Set up',
      false,
    ],
    [
      'one whose sign-in is being checked',
      codexSnapshot({ signed_in: false, checking: true, tests_after_sign_in: true }),
      { tone: null, text: 'Checking its sign-in' },
      'Set up',
      true,
    ],
    [
      'one whose install failed',
      opencodeSnapshot({
        ...MISSING,
        own_copy: { ...OWN, state: 'failed', reason: 'The download failed with HTTP 503.' },
        set_up_step: 'install',
      }),
      {
        tone: 'attention',
        text: 'Could not be installed. The download failed with HTTP 503. Set up downloads OpenCode 2.5.1 (136 MB).',
      },
      'Set up',
      false,
    ],
    [
      'signed out, with a sign-in Set up starts',
      codexSnapshot({ signed_in: false, set_up_step: 'sign_in', tests_after_sign_in: true }),
      {
        tone: 'attention',
        text: 'Not signed in. Set up starts its sign-in, then sends one short test request on that account.',
      },
      'Set up',
      true,
    ],
    [
      'signed out, with a sign-in no safety test follows',
      codexSnapshot({ signed_in: false, set_up_step: 'sign_in' }),
      { tone: 'attention', text: 'Not signed in. Set up starts its sign-in.' },
      'Set up',
      true,
    ],
    [
      'in a sign-in OpenAlgo started',
      codexSnapshot({ signed_in: false, signing_in: true, tests_after_sign_in: true }),
      { tone: 'attention', text: 'Waiting for you to sign in' },
      'Set up',
      true,
    ],
    [
      'not available here folds too',
      grokSnapshot({ available: false, installed: false, path: null, version: null }),
      { tone: null, text: 'Not available here' },
      'Manage',
      false,
    ],
    [
      'below the floor',
      codexSnapshot({ needs_update: true }),
      { tone: 'attention', text: 'Needs an update' },
      'Set up',
      true,
    ],
    [
      'signed out',
      claudeSnapshot({ signed_in: false }),
      { tone: 'attention', text: 'Not signed in' },
      'Set up',
      true,
    ],
    [
      'a chat engine found signed in, whose safety test Set up starts',
      claudeSnapshot({ set_up_step: 'test' }),
      {
        tone: 'attention',
        text: 'Signed in, not set up yet. Set up sends one short test request on its account.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test costs an API key',
      claudeSnapshot({ set_up_step: 'test', test_paid_with: 'api_key' }),
      {
        tone: 'attention',
        text: 'Signed in, not set up yet. Set up sends one short test request, billed to its API key.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine with several sign-ins, where the one that pays is not known',
      opencodeSnapshot({ set_up_step: 'test', test_paid_with: 'either' }),
      {
        tone: 'attention',
        text: 'Signed in, not set up yet. Set up sends one short test request on the account or API key its model uses.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine on its free models',
      opencodeSnapshot({ set_up_step: 'test' }),
      {
        tone: 'attention',
        text: 'Signed in, not set up yet. Set up sends one short test request on its free models.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test did not finish',
      claudeSnapshot({ set_up_step: 'test', last_test: UNFINISHED }),
      {
        tone: 'attention',
        text: "OpenAlgo stopped while Claude Code's safety check ran, so it did not finish. Set up tries again, with one short test request on its account.",
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose unfinished safety test already says to try again',
      claudeSnapshot({
        set_up_step: 'test',
        last_test: {
          ...UNFINISHED,
          message:
            "The safety test of Claude Code did not finish. Claude Code's reply failed in OpenAlgo. Try again.",
        },
      }),
      {
        tone: 'attention',
        text: "The safety test of Claude Code did not finish. Claude Code's reply failed in OpenAlgo. Set up tries again, with one short test request on its account.",
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test did not finish, with automatic tests off',
      claudeSnapshot({ last_test: UNFINISHED }),
      { tone: 'attention', text: 'Has not passed the safety test yet' },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test needs another model',
      opencodeSnapshot({ last_test: UNFINISHED, test_note: 'Choose a model below.' }),
      {
        tone: 'attention',
        text: 'OpenCode did not answer its safety test. Test another model.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine before a safety test the trader starts',
      claudeSnapshot(),
      { tone: 'attention', text: 'Signed in, not set up yet' },
      'Set up',
      true,
    ],
    [
      'a chat engine that could not say whether it is signed in',
      claudeSnapshot({ signed_in: null }),
      { tone: 'attention', text: 'Sign-in not known, not set up yet' },
      'Set up',
      true,
    ],
    [
      'an engine with no chats that could not say whether it is signed in',
      grokSnapshot({ signed_in: null }),
      { tone: null, text: 'Sign-in not known' },
      'Manage',
      true,
    ],
    [
      'a chat engine that passed on the program at another path',
      claudeSnapshot({ last_test: { ...REFUSED, result: 'pass', message: '', refused: false } }),
      { tone: 'attention', text: 'Changed since its safety test' },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test did not finish',
      claudeSnapshot({
        last_test: { ...REFUSED, message: '', refused: false },
      }),
      { tone: 'attention', text: 'Has not passed the safety test yet' },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test needs something first',
      claudeSnapshot({ test_refusal: 'There is no OpenAlgo API key yet.', last_test: REFUSED }),
      { tone: 'attention', text: 'There is no OpenAlgo API key yet.' },
      'Set up',
      true,
    ],
    [
      'a chat engine whose first safety test could not start',
      claudeSnapshot({ set_up_step: 'test', last_test: REFUSED }),
      {
        tone: 'attention',
        text: 'The safety test could not start. Both engine slots are busy. Set up tries again, with one short test request on its account.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose refused safety test already says to try again',
      claudeSnapshot({
        set_up_step: 'test',
        last_test: { ...REFUSED, message: "OpenAlgo's tools could not start. Try again." },
      }),
      {
        tone: 'attention',
        text: "The safety test could not start. OpenAlgo's tools could not start. Set up tries again, with one short test request on its account.",
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose first safety test could not start, with automatic tests off now',
      claudeSnapshot({ last_test: REFUSED }),
      {
        tone: 'attention',
        text: 'The safety test could not start. Both engine slots are busy. Press Test to try again.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine whose safety test after an update could not start',
      claudeSnapshot({ enabled: true, changed_since_test: true, last_test: REFUSED }),
      {
        tone: 'attention',
        text: 'The safety test could not start. Both engine slots are busy. OpenAlgo tries again within the hour, or press Test.',
      },
      'Set up',
      true,
    ],
    [
      'a chat engine OpenAlgo is testing again after an update',
      claudeSnapshot({ changed_since_test: true, retesting: true }),
      { tone: null, text: 'Testing after an update' },
      'Manage',
      true,
    ],
    [
      'a chat engine whose program changed since it passed',
      claudeSnapshot({
        enabled: true,
        changed_since_test: true,
        last_test: { ...REFUSED, result: 'pass', message: '', refused: false },
      }),
      { tone: 'attention', text: 'Changed since its safety test' },
      'Set up',
      true,
    ],
    [
      'an engine in its first safety test',
      claudeSnapshot({ testing: true }),
      { tone: null, text: 'Checking safety' },
      'Manage',
      true,
    ],
    [
      'an engine whose first safety test is about to start',
      claudeSnapshot({ test_waiting: true }),
      { tone: null, text: 'Checking safety' },
      'Manage',
      true,
    ],
    [
      'passed its safety test, then switched off',
      claudeSnapshot({ confinement: 'confined', switched_off: true }),
      { tone: 'attention', text: 'Off. Run its safety test to use it again' },
      'Set up',
      true,
    ],
    [
      'switched off, with another program since',
      claudeSnapshot({ changed_since_test: true, switched_off: true }),
      { tone: 'attention', text: 'Off. Run its safety test to use it again' },
      'Set up',
      true,
    ],
    [
      'passed its safety test, with its account',
      claudeSnapshot({ confinement: 'confined', enabled: true, account: 'trader@example.com' }),
      { tone: 'ready', text: 'Ready · trader@example.com' },
      'Manage',
      true,
    ],
    [
      'failed its safety test',
      claudeSnapshot({ confinement: 'cannot_confine' }),
      { tone: 'attention', text: 'Did not pass the safety test' },
      'Manage',
      true,
    ],
  ]

  it.each(vectors)('%s', (_name, engine, status, action, featured) => {
    expect(engineStatus(engine)).toEqual({ status, action, featured })
  })

  it.each([
    [
      claudeSnapshot({ set_up_step: 'test', last_test: UNFINISHED }),
      'Has not passed the safety test yet',
    ],
    [
      claudeSnapshot({ set_up_step: 'test', last_test: REFUSED }),
      'The safety test could not start',
    ],
    [claudeSnapshot({ set_up_step: 'test' }), 'Signed in, not set up yet'],
    [codexSnapshot({ signed_in: false, set_up_step: 'sign_in' }), 'Not signed in'],
    [
      codexSnapshot({ ...MISSING, cli_path: '/gone/codex', reason: 'It is gone.' }),
      'Does not start',
    ],
  ])('leaves the reason and the next step to the open card', (engine, text) => {
    expect(engineStatus(engine, true).status).toEqual({ tone: 'attention', text })
  })
})

describe('modelsStatus', () => {
  it('names the count and the default', () => {
    expect(modelsStatus([model({ display_name: 'Sonnet', is_default: true }), model({})])).toEqual({
      status: { tone: 'ready', text: '2 models · Sonnet by default' },
      action: 'Manage',
    })
  })

  it('offers set up when there are none', () => {
    expect(modelsStatus([])).toEqual({ status: { tone: null, text: 'None yet' }, action: 'Set up' })
  })

  it('has no dot when every model is switched off', () => {
    expect(modelsStatus([model({ enabled: false })]).status).toEqual({
      tone: null,
      text: '1 model',
    })
  })
})

describe('tradingStatus', () => {
  it('says where an approved order lands', () => {
    expect(tradingStatus(false, false)).toEqual({ tone: null, text: 'Off' })
    expect(tradingStatus(true, false)).toEqual({
      tone: 'attention',
      text: 'On · Live: approved orders reach your broker',
    })
    expect(tradingStatus(true, true)).toEqual({
      tone: 'ready',
      text: 'On · Analyzer mode: orders stay in the sandbox',
    })
    expect(tradingStatus(true, null)).toEqual({ tone: 'ready', text: 'On' })
  })
})

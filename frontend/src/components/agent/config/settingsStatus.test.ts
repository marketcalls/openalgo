import { describe, expect, it } from 'vitest'
import type { AgentModel } from '@/api/agent'
import type { EngineSnapshot } from '@/api/agentEngines'
import { claudeSnapshot, codexSnapshot, grokSnapshot } from '@/test/engineFixtures'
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
      claudeSnapshot({ tests_on_set_up: true }),
      {
        tone: 'attention',
        text: 'Signed in, not set up yet. Set up sends one short test request on its account.',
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
      claudeSnapshot({ tests_on_set_up: true, last_test: REFUSED }),
      {
        tone: 'attention',
        text: 'The safety test could not start. Both engine slots are busy. Set up tries again, with one short test request on its account.',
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

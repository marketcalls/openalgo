import { describe, expect, it } from 'vitest'
import type { AgentModel } from '@/api/agent'
import type { EngineSnapshot } from '@/api/agentEngines'
import { claudeSnapshot, codexSnapshot, grokSnapshot } from '@/test/engineFixtures'
import { builtinConnector, customConnector, moduleConnector } from '@/test/mcpFixtures'
import {
  connectorStatus,
  engineStatus,
  modelsStatus,
  type RowStatus,
  tradingStatus,
} from './settingsStatus'

function model(overrides: Partial<AgentModel>): AgentModel {
  return {
    display_name: 'GPT',
    enabled: true,
    is_default: false,
    ...overrides,
  } as AgentModel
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
      'a chat engine before its safety test',
      claudeSnapshot(),
      { tone: 'attention', text: 'Run the safety test' },
      'Set up',
      true,
    ],
    [
      'confined and off',
      claudeSnapshot({ confinement: 'confined' }),
      { tone: null, text: 'Off for chats' },
      'Manage',
      true,
    ],
    [
      'confined and on, with its account',
      claudeSnapshot({ confinement: 'confined', enabled: true, account: 'trader@example.com' }),
      { tone: 'ready', text: 'Ready · trader@example.com' },
      'Manage',
      true,
    ],
    [
      'failed its safety test',
      claudeSnapshot({ confinement: 'cannot_confine' }),
      { tone: 'attention', text: 'Kept off for chats' },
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

describe('connectorStatus', () => {
  it('starts with where the connector comes from', () => {
    expect(connectorStatus(builtinConnector()).text).toMatch(/^Built in · On · \d+ tools?$/)
    expect(connectorStatus(customConnector()).text).toBe('Added by you · Off')
    expect(connectorStatus(moduleConnector())).toEqual({
      tone: null,
      text: 'From a vendor · Off · Needs your key',
    })
  })

  it('says a connector needs a sign-in, on or off', () => {
    const asks = { headers: [], oauth: { state: 'needs_sign_in' as const } }
    expect(connectorStatus(customConnector(asks))).toEqual({
      tone: 'attention',
      text: 'Added by you · Off · Needs sign-in',
    })
    expect(connectorStatus(customConnector({ ...asks, enabled: true }))).toEqual({
      tone: 'attention',
      text: 'Added by you · Needs sign-in',
    })
    expect(
      connectorStatus(customConnector({ headers: [], oauth: { state: 'signed_in' } }))
    ).toEqual({ tone: null, text: 'Added by you · Off' })
  })

  it('marks an enabled connector that does not answer', () => {
    expect(connectorStatus(builtinConnector({ status: 'unavailable' }))).toEqual({
      tone: 'attention',
      text: 'Built in · Not answering',
    })
  })
})

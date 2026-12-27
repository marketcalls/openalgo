import { describe, expect, it } from 'vitest'
import type { EngineSnapshot } from '@/api/agentEngines'
import {
  claudeSnapshot,
  codexSnapshot,
  engineModelRow,
  grokSnapshot,
  modelRow,
} from '@/test/engineFixtures'
import { type EngineReadiness, holdsTurns, turnRefusal } from './engines'

const claudeRow = engineModelRow('claude_code', 'Claude Code', { id: 2 })

function readiness(engines: EngineSnapshot[]): EngineReadiness {
  return { engines: new Map(engines.map((engine) => [engine.kind, engine])) }
}

function readyClaude(overrides: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return claudeSnapshot({ enabled: true, confinement: 'confined', ...overrides })
}

const OUTDATED =
  'Claude Code 2.0.1 is older than 2.1.0, the version OpenAlgo needs. Update Claude Code on the machine running OpenAlgo.'
const UNAVAILABLE = 'Claude Code is not available on this server.'
const NOT_INSTALLED =
  'Claude Code is not installed on the machine running OpenAlgo. Install it, choose Check again in Agent settings, then try once more.'

describe('turnRefusal', () => {
  it('refuses nothing for an API model, an engine that can answer, or before the listing answers', () => {
    const ready = readiness([readyClaude()])
    expect(turnRefusal(modelRow(), ready)).toBeNull()
    expect(turnRefusal(claudeRow, ready)).toBeNull()
    expect(turnRefusal(claudeRow, null)).toBeNull()
  })

  const vectors: Array<[string, Partial<EngineSnapshot>, string]> = [
    [
      'not checked yet',
      { checked_at: null },
      'OpenAlgo has not checked Claude Code yet. Choose Check again in Agent settings, then try once more.',
    ],
    [
      'not available on this server',
      { available: false, unavailable_reason: UNAVAILABLE },
      UNAVAILABLE,
    ],
    ['not installed', { installed: false, path: null, version: null }, NOT_INSTALLED],
    ['found, but it could not be asked', { version: null }, NOT_INSTALLED],
    ['outdated', { needs_update: true, version: '2.0.1', reason: OUTDATED }, OUTDATED],
    [
      'signed out',
      { signed_in: false },
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as Agent settings shows, then choose Check again.',
    ],
    [
      'kept off after it used its own tools',
      { confinement: 'cannot_confine' },
      'Claude Code used one of its own tools, so it answers no chat until it passes the safety test.',
    ],
    [
      'on without a passed safety test',
      { confinement: 'untested', signed_in: false },
      'Run the safety test for Claude Code in Agent settings, before chatting with it.',
    ],
    [
      'changed since its safety test',
      { confinement: 'untested', changed_since_test: true },
      'Claude Code changed since its safety test. Run Test again in Agent settings.',
    ],
    [
      'changed since its safety test and being tested again by OpenAlgo',
      { confinement: 'untested', changed_since_test: true, retesting: true },
      'Claude Code was updated and is being safety-tested again. Try again in a minute.',
    ],
    [
      'changed since its safety test and signed out, which the route names first',
      { confinement: 'untested', changed_since_test: true, signed_in: false },
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as Agent settings shows, then choose Check again.',
    ],
    [
      'on and in its first safety test',
      { confinement: 'untested', testing: true },
      "OpenAlgo is running Claude Code's safety check. Try again in a minute.",
    ],
    [
      'off and about to have its first safety test',
      { confinement: 'untested', enabled: false, test_waiting: true },
      "OpenAlgo is running Claude Code's safety check. Try again in a minute.",
    ],
    [
      'never tested, which is all it waits for',
      { confinement: 'untested', enabled: false },
      'Run the safety test for Claude Code in Agent settings, before chatting with it.',
    ],
    [
      'switched off after it passed, before its program is looked at',
      { enabled: false, switched_off: true, signed_in: false },
      'Claude Code is off. Run Test in Agent settings to use it in chats again.',
    ],
    [
      'switched off, with another program since',
      { confinement: 'untested', changed_since_test: true, enabled: false, switched_off: true },
      'Claude Code is off. Run Test in Agent settings to use it in chats again.',
    ],
  ]

  it.each(
    vectors
  )('refuses an engine that is %s, in the route sentence', (_name, overrides, sentence) => {
    expect(turnRefusal(claudeRow, readiness([readyClaude(overrides)]))).toBe(sentence)
  })

  it('names an engine whose chats are not in this release before anything else', () => {
    const grokRow = engineModelRow('grok', 'Grok Build', { id: 3 })
    const engines = [readyClaude(), grokSnapshot({ enabled: true })]

    expect(turnRefusal(grokRow, readiness(engines))).toBe(
      'Grok Build chats come in a later update.'
    )
    expect(
      turnRefusal(
        grokRow,
        readiness([grokSnapshot({ enabled: false, confinement: 'cannot_confine' })])
      )
    ).toBe('Grok Build chats come in a later update.')
  })

  it('asks for the safety test of a Codex that is on and untested', () => {
    const codexRow = engineModelRow('codex', 'Codex', { id: 3 })

    expect(turnRefusal(codexRow, readiness([codexSnapshot({ enabled: true })]))).toBe(
      'Run the safety test for Codex in Agent settings, before chatting with it.'
    )
    expect(
      turnRefusal(codexRow, readiness([codexSnapshot({ enabled: true, confinement: 'confined' })]))
    ).toBeNull()
  })

  it('refuses a row that names no engine the listing knows', () => {
    const stray = engineModelRow('claude_code', 'Claude Code', {
      model_name: 'retired/default',
      display_name: 'Retired: its default model',
    })

    expect(turnRefusal(stray, readiness([readyClaude()]))).toBe(
      "Retired: its default model does not name an engine OpenAlgo knows. Remove it from the model list, then pick the engine again in a chat's model menu."
    )
  })
})

describe('holdsTurns', () => {
  const report = {
    routineId: 3,
    routine: 'Desk',
    runId: 9,
    runChat: 68,
    at: '2026-12-11T03:50:00',
    question: null,
  }
  const stored = { id: 'stored-41', runId: null, report: null, origin: null }
  const reported = { ...stored, report }
  const printed = { ...stored, origin: 'code_run' as const }
  const answer = { ...stored, id: 'stored-42' }

  it("reads a chat of reports and a Code run's output as one with no turn", () => {
    expect(holdsTurns([])).toBe(false)
    expect(holdsTurns([reported, reported])).toBe(false)
    expect(holdsTurns([printed, reported])).toBe(false)
  })

  it("reads an AI run's question as a turn before its answer is stored", () => {
    expect(holdsTurns([{ ...stored, origin: 'routine' as const }])).toBe(true)
  })

  it('reads an answer, or a message the trader typed, as a turn', () => {
    expect(holdsTurns([printed, answer])).toBe(true)
    expect(holdsTurns([reported, answer])).toBe(true)
    expect(holdsTurns([{ ...stored, origin: 'check_back' as const }])).toBe(true)
  })

  it('reads a question the server never stored as no turn, and one it started as a turn', () => {
    const refused = { ...stored, id: 'user-3' }
    expect(holdsTurns([reported, refused, { ...refused, id: 'assistant-4' }])).toBe(false)
    expect(holdsTurns([reported, { ...refused, id: 'assistant-4', runId: 'run-1' }])).toBe(true)
  })
})

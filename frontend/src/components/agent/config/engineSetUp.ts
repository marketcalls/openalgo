import type { EngineOwnCopy, EngineSnapshot } from '@/api/agentEngines'
import { CHAT_ENGINES } from '@/lib/agent/engines'
import { engineRowState } from './engineRowState'

export function megabytes(bytes: number): number {
  return Math.round(bytes / 1_000_000)
}

/** How far OpenAlgo's own install of an engine is. */
export function downloaded(engine: EngineSnapshot, copy: EngineOwnCopy): string {
  const name = `${engine.title} ${copy.version}`
  return copy.done < copy.bytes
    ? `Installing ${name}: ${megabytes(copy.done)} of ${megabytes(copy.bytes)} MB`
    : `Installing ${name}: checking the download`
}

/** The one request a safety test sends, and what pays for it. */
function testCost(engine: EngineSnapshot): string {
  switch (engine.sign_in_method) {
    case 'free':
      return 'one short test request on its free models'
    case 'api_key':
      return 'one short test request, billed to its API key'
    default:
      return 'one short test request on its account'
  }
}

/** What one press of Set up starts and spends; null when it only opens the row. */
export function setUpStarts(engine: EngineSnapshot): string | null {
  const copy = engine.own_copy
  const tests = engine.tests_after_sign_in
  switch (engine.set_up_step) {
    case 'install': {
      if (!copy) return null
      const download = `Set up downloads ${engine.title} ${copy.version} (${megabytes(copy.bytes)} MB)`
      return tests
        ? `${download}, then sends one short test request on its free models, or on an account it is signed in to`
        : download
    }
    case 'sign_in':
      return tests
        ? 'Set up starts its sign-in, then sends one short test request on that account'
        : 'Set up starts its sign-in'
    case 'test':
      return `Set up sends ${testCost(engine)}`
    default:
      return null
  }
}

/** What runs a safety test that did not start or finish again; in an `open` row, Test does. */
export function nextTry(engine: EngineSnapshot, open: boolean): string {
  if (engine.changed_since_test) return 'OpenAlgo tries again within the hour, or press Test.'
  return engine.set_up_step === 'test' && !open
    ? `Set up tries again, with ${testCost(engine)}.`
    : 'Press Test to try again.'
}

/** Where a step of setting an engine up stands. */
export interface SetUpLine {
  step: 'Install' | 'Sign in' | 'Safety test'
  state: 'done' | 'now' | 'stopped' | 'next'
  text: string
}

function installLine(engine: EngineSnapshot): SetUpLine {
  const copy = engine.own_copy
  const line = (state: SetUpLine['state'], text: string): SetUpLine => ({
    step: 'Install',
    state,
    text,
  })
  if (engine.installed) return line('done', engine.version ? `Version ${engine.version}` : 'Done')
  switch (copy?.state) {
    case 'installing':
      return line('now', 'Under way. It goes on when you close this page')
    case 'installed':
      return line('now', 'Installed, being checked')
    case 'failed':
      return line('stopped', 'It could not be installed')
    default:
      return line('now', 'Not installed yet')
  }
}

function signInLine(engine: EngineSnapshot): SetUpLine {
  const line = (state: SetUpLine['state'], text: string): SetUpLine => ({
    step: 'Sign in',
    state,
    text,
  })
  if (!engine.installed) return line('next', 'Once it is installed')
  if (engine.signed_in === true) {
    if (engine.sign_in_method === 'free') return line('done', 'Not needed for its free models')
    return line('done', engine.account ? `As ${engine.account}` : 'Done')
  }
  if (engine.signing_in) return line('now', 'Waiting for you to sign in')
  return line('now', engine.signed_in === false ? 'Not signed in yet' : 'Not known')
}

function testLine(engine: EngineSnapshot): SetUpLine {
  const last = engine.last_test
  const line = (state: SetUpLine['state'], text: string): SetUpLine => ({
    step: 'Safety test',
    state,
    text,
  })
  if (engine.testing) return line('now', 'Running, usually for a minute or two')
  if (engine.test_waiting) return line('now', 'Starts by itself in a moment')
  if (engine.confinement === 'confined') return line('done', 'Passed')
  if (!engine.installed) {
    return line(
      'next',
      engine.tests_after_sign_in
        ? 'Starts by itself after the steps above, with one short request'
        : 'Press Test after the steps above'
    )
  }
  if (engineRowState(engine) !== 'untested') {
    return line(
      'next',
      engine.tests_after_sign_in
        ? 'Starts by itself once it is signed in, with one short request on that account'
        : 'Press Test once it is signed in'
    )
  }
  if (last) return line('stopped', last.refused ? 'It could not start' : 'It did not finish')
  return line('now', engine.test_refusal ? 'Cannot run yet' : 'Press Test')
}

/**
 * The steps from nothing to ready of an engine that answers chats, and where each stands;
 * null for one that needs none of them now: ready, failed, switched off or updated.
 */
export function setUpLines(engine: EngineSnapshot): SetUpLine[] | null {
  const state = engineRowState(engine)
  const settingUp = state === 'not_installed' || state === 'signed_out' || state === 'untested'
  if (!settingUp || !CHAT_ENGINES.has(engine.kind)) return null
  if (engine.switched_off || engine.changed_since_test || engine.last_test?.result === 'pass') {
    return null
  }
  return [installLine(engine), signInLine(engine), testLine(engine)]
}

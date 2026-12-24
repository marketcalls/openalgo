import type { EngineOwnCopy, EngineSnapshot, EngineTestPayer } from '@/api/agentEngines'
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

/**
 * Why a missing engine is not just missing: the path saved for it, or OpenAlgo's own copy of
 * it, does not start. Null while that is still being checked.
 */
export function whyNotRunning(engine: EngineSnapshot): string | null {
  if (engine.installed || engine.checking || engine.own_copy?.state === 'installing') return null
  if (engine.cli_path === null && engine.own_copy?.state !== 'installed') return null
  return engine.reason?.trim() || `${engine.title} does not start on this machine.`
}

const TEST_COST: Record<EngineTestPayer, string> = {
  free: 'one short test request on its free models',
  account: 'one short test request on its account',
  api_key: 'one short test request, billed to its API key',
  either: 'one short test request on the account or API key its model uses',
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
        ? `${download}, then sends one short test request on its free models, or on the account or API key it is signed in with`
        : download
    }
    case 'sign_in':
      return tests
        ? 'Set up starts its sign-in, then sends one short test request on that account'
        : 'Set up starts its sign-in'
    case 'test':
      return `Set up sends ${TEST_COST[engine.test_paid_with]}`
    default:
      return null
  }
}

/** What runs a safety test that did not start or finish again, as the engine's card says it. */
export function testAgain(engine: EngineSnapshot): string {
  return engine.changed_since_test
    ? 'OpenAlgo tries again within the hour, or press Test.'
    : 'Press Test to try again.'
}

/** The same on the engine's row, where Set up does it and says what it spends. */
export function setUpAgain(engine: EngineSnapshot): string {
  return engine.set_up_step === 'test' && !engine.changed_since_test
    ? `Set up tries again, with ${TEST_COST[engine.test_paid_with]}.`
    : testAgain(engine)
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
  if (engine.checking) {
    return line('now', copy?.state === 'installed' ? 'Installed, being checked' : 'Looking for it')
  }
  if (whyNotRunning(engine)) return line('stopped', 'It does not start')
  switch (copy?.state) {
    case 'installing':
      return line('now', 'Under way. It goes on when you close this page')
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
  if (engine.checking) return line('now', 'Being checked')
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
    // Set up asks for the test after its download; the card's own Install, offered then, does not.
    const follows = engine.tests_after_sign_in && engine.set_up_step !== 'install'
    return line(
      'next',
      follows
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

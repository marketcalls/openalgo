import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  antigravitySnapshot,
  claudeSnapshot,
  codexSnapshot,
  engineModelRow,
  listing,
  opencodeSnapshot,
  signInFlow,
  testOutcome,
} from '@/test/engineFixtures'
import {
  addEngineModel,
  cancelEngineSignIn,
  engineErrorMessage,
  getEngineSignIn,
  getEngines,
  refreshEngines,
  signOutEngine,
  startEngineSignIn,
  testEngine,
  updateEngine,
} from './agentEngines'

const client = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}))

vi.mock('./client', () => ({ webClient: client }))

beforeEach(() => {
  for (const method of Object.values(client)) method.mockReset()
})

describe('engine routes', () => {
  it('lists the engines from the data envelope', async () => {
    const body = listing([codexSnapshot()], {
      refreshing: true,
      run_as: { user: 'openalgo', home: '/opt/openalgo/tmp' },
    })
    client.get.mockResolvedValue({ data: { status: 'success', data: body } })

    expect(await getEngines()).toEqual(body)
    expect(client.get).toHaveBeenCalledWith('/agent/api/engines')
  })

  it('reads a listing with missing fields as empty rather than failing', async () => {
    client.get.mockResolvedValue({ data: { status: 'success', data: {} } })

    expect(await getEngines()).toEqual({
      engines: [],
      refreshing: false,
      run_as: null,
      command_shell: 'sh',
      docker: null,
    })
  })

  it('reads the container and its home volume, and a malformed one as no Docker', async () => {
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: { engines: [], docker: { container: 'openalgo-web', volume: 'openalgo_home' } },
      },
    })
    expect((await getEngines()).docker).toEqual({
      container: 'openalgo-web',
      volume: 'openalgo_home',
    })

    client.get.mockResolvedValue({
      data: { status: 'success', data: { engines: [], docker: { container: 7 } } },
    })
    expect((await getEngines()).docker).toBeNull()
  })

  it('carries no preview switch, even from a server that still sends one', async () => {
    client.get.mockResolvedValue({
      data: { status: 'success', data: { engines: [], preview: true } },
    })

    expect(await getEngines()).not.toHaveProperty('preview')
  })

  it('reads each engine as off, and its flags as unset, unless the server says otherwise', async () => {
    const {
      enabled: _enabled,
      changed_since_test: _changed,
      confinement_reason: _reason,
      loads_personal_instructions: _instructions,
      sandbox_blocked: _sandbox,
      signs_in_own_home: _ownHome,
      ...older
    } = codexSnapshot()
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: {
          engines: [
            claudeSnapshot({
              enabled: true,
              changed_since_test: true,
              confinement: 'cannot_confine',
              confinement_reason: 'Claude Code ran a shell command during the test.',
              loads_personal_instructions: true,
              sandbox_blocked: true,
              signs_in_own_home: true,
            }),
            older,
            codexSnapshot({ kind: 'grok', confinement_reason: '   ' }),
          ],
        },
      },
    })

    const read = await getEngines()
    expect(read.engines.map((engine) => engine.enabled)).toEqual([true, false, false])
    expect(read.engines.map((engine) => engine.confinement_reason)).toEqual([
      'Claude Code ran a shell command during the test.',
      null,
      null,
    ])
    expect(read.engines.map((engine) => engine.loads_personal_instructions)).toEqual([
      true,
      false,
      false,
    ])
    expect(read.engines.map((engine) => engine.sandbox_blocked)).toEqual([true, false, false])
    expect(read.engines.map((engine) => engine.signs_in_own_home)).toEqual([true, false, false])
    expect(read.engines.map((engine) => engine.changed_since_test)).toEqual([true, false, false])
  })

  it('reads the tools that switch an engine off, and anything odd as none', async () => {
    const { tripped_by: _tripped, ...older } = antigravitySnapshot()
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: {
          engines: [
            antigravitySnapshot(),
            older,
            codexSnapshot({ kind: 'grok', tripped_by: 'read_resource' as unknown as string[] }),
            codexSnapshot({
              kind: 'opencode',
              tripped_by: ['list_resources', 7, ' ', null] as unknown as string[],
            }),
          ],
        },
      },
    })

    const read = await getEngines()
    expect(read.engines.map((engine) => engine.tripped_by)).toEqual([
      ['list_resources', 'read_resource', 'manage_task'],
      [],
      [],
      ['list_resources'],
    ])
  })

  it('reads the sign-out command and a per-provider sign-in, and anything odd as none', async () => {
    const {
      sign_out_command: _signOut,
      sign_in_per_provider: _perProvider,
      sign_ins: _signIns,
      ...older
    } = opencodeSnapshot()
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: {
          engines: [
            opencodeSnapshot(),
            older,
            claudeSnapshot({ sign_out_command: '  ', sign_in_per_provider: 'yes' as never }),
          ],
        },
      },
    })

    const read = await getEngines()
    expect(read.engines.map((engine) => engine.sign_out_command)).toEqual([
      "& 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd' auth logout",
      null,
      null,
    ])
    expect(read.engines.map((engine) => engine.sign_in_per_provider)).toEqual([true, false, false])
    expect(read.engines.map((engine) => engine.sign_ins)).toEqual([[], [], []])
  })

  it('reads a kept own copy, what is left of it, and a held sign-in', async () => {
    const copy = {
      state: 'kept',
      version: '1.6.1',
      bytes: 49_363_859,
      done: 0,
      reason: 'Another OpenAlgo install still uses it.',
      only_own: true,
      left: true,
    }
    const body = listing([
      { ...codexSnapshot(), own_copy: copy, holds_sign_in: true },
      { ...claudeSnapshot(), own_copy: { ...copy, left: 'yes' }, holds_sign_in: 'yes' },
    ])
    client.get.mockResolvedValue({ data: { status: 'success', data: body } })

    const [kept, odd] = (await getEngines()).engines
    expect(kept.own_copy).toEqual(copy)
    expect(kept.holds_sign_in).toBe(true)
    expect(odd.own_copy?.left).toBe(false)
    expect(odd.holds_sign_in).toBe(false)
  })

  it('reads the Command Prompt forms, and anything that is not a string as none', async () => {
    const command = "& 'C:\\npm\\opencode.cmd' auth login"
    const prompt = '"C:\\npm\\opencode.cmd" auth login'
    const { command_prompt_forms: _forms, ...older } = opencodeSnapshot()
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: {
          engines: [
            opencodeSnapshot({
              command_prompt_forms: { [command]: prompt, other: 7, blank: ' ' } as never,
            }),
            older,
            claudeSnapshot({ command_prompt_forms: ['x'] as never }),
          ],
        },
      },
    })

    const read = await getEngines()
    expect(read.engines.map((engine) => engine.command_prompt_forms)).toEqual([
      { [command]: prompt },
      {},
      {},
    ])
  })

  it('reads a safety test while it runs, and how the last one ended', async () => {
    const { retesting: _retesting, testing: _testing, last_test: _last, ...older } = codexSnapshot()
    const ended = {
      result: 'pass' as const,
      message: 'Claude Code 2.1.341 passed.',
      at: 1765000000,
      automatic: true,
      version: '2.1.341',
      refused: true,
    }
    client.get.mockResolvedValue({
      data: {
        status: 'success',
        data: {
          engines: [
            claudeSnapshot({ retesting: true, testing: true, last_test: ended }),
            older,
            codexSnapshot({ kind: 'grok', last_test: { ...ended, message: '   ' } }),
          ],
        },
      },
    })

    const read = await getEngines()
    expect(read.engines.map((engine) => engine.retesting)).toEqual([true, false, false])
    expect(read.engines.map((engine) => engine.last_test)).toEqual([ended, null, null])
    expect(read.engines.map((engine) => engine.testing)).toEqual([true, false, false])
  })

  it('runs the safety test and reads its result, sentence and snapshot', async () => {
    const answer = testOutcome()
    client.post.mockResolvedValue({ data: { status: 'success', data: answer } })

    expect(await testEngine('claude_code')).toEqual(answer)
    expect(client.post).toHaveBeenCalledWith('/agent/api/engines/claude_code/test', {})
  })

  it('names the model to test on, or null for its default, only when one is chosen', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', data: testOutcome() } })

    await testEngine('opencode', 'baseten/deepseek-v4.1-flash')
    await testEngine('opencode', null)

    expect(client.post).toHaveBeenNthCalledWith(1, '/agent/api/engines/opencode/test', {
      model: 'baseten/deepseek-v4.1-flash',
    })
    expect(client.post).toHaveBeenNthCalledWith(2, '/agent/api/engines/opencode/test', {
      model: null,
    })
  })

  it('reads an unknown test result as a failure and a missing snapshot as null', async () => {
    client.post.mockResolvedValue({
      data: { status: 'success', data: { result: 'passed', message: 42 } },
    })

    expect(await testEngine('claude_code')).toEqual({
      result: 'fail',
      message: '',
      model: null,
      reached: false,
      snapshot: null,
    })

    client.post.mockResolvedValue({
      data: {
        status: 'success',
        data: { result: 'inconclusive', message: 'Try again.', snapshot: claudeSnapshot() },
      },
    })
    const read = await testEngine('claude_code')
    expect(read.result).toBe('inconclusive')
    expect(read.snapshot?.kind).toBe('claude_code')
  })

  it('adds an engine model, its default or a listed one, and reads the new row', async () => {
    const row = engineModelRow('claude_code', 'Claude Code', { id: 9 })
    client.post.mockResolvedValue({
      data: { status: 'success', data: row, message: 'Added Claude Code: its default model.' },
    })

    const added = await addEngineModel('claude_code', null)
    expect(client.post).toHaveBeenLastCalledWith('/agent/api/engines/claude_code/models', {
      model: null,
    })
    expect(added).toEqual({ data: row, message: 'Added Claude Code: its default model.' })

    client.post.mockResolvedValue({ data: { status: 'success', data: row } })
    expect((await addEngineModel('claude_code', 'claude-opus-5-5')).message).toBe('')
    expect(client.post).toHaveBeenLastCalledWith('/agent/api/engines/claude_code/models', {
      model: 'claude-opus-5-5',
    })
  })

  it('keeps PowerShell as the command shell and reads anything else as sh', async () => {
    client.get.mockResolvedValueOnce({
      data: { status: 'success', data: { command_shell: 'powershell' } },
    })
    expect((await getEngines()).command_shell).toBe('powershell')

    client.get.mockResolvedValueOnce({
      data: { status: 'success', data: { command_shell: 'cmd' } },
    })
    expect((await getEngines()).command_shell).toBe('sh')
  })

  it('starts a refresh', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', data: { refreshing: true } } })

    await refreshEngines()
    expect(client.post).toHaveBeenCalledWith('/agent/api/engines/refresh', {})
  })

  it('saves and clears the program path override', async () => {
    client.put.mockResolvedValue({ data: { status: 'success', data: codexSnapshot() } })

    await updateEngine('codex', { cli_path: '/opt/codex/bin/codex' })
    await updateEngine('codex', { cli_path: null })

    expect(client.put).toHaveBeenNthCalledWith(1, '/agent/api/engines/codex', {
      cli_path: '/opt/codex/bin/codex',
    })
    expect(client.put).toHaveBeenNthCalledWith(2, '/agent/api/engines/codex', { cli_path: null })
  })

  it('starts, polls and cancels a device sign-in', async () => {
    const flow = signInFlow()
    client.post.mockResolvedValue({ data: { status: 'success', data: flow } })
    client.get.mockResolvedValue({ data: { status: 'success', data: flow } })
    client.delete.mockResolvedValue({
      data: { status: 'success', data: { ...flow, state: 'cancelled' } },
    })

    expect(await startEngineSignIn('grok')).toEqual(flow)
    expect(client.post).toHaveBeenLastCalledWith('/agent/api/engines/grok/sign-in', {
      force: false,
    })
    await startEngineSignIn('codex', true)
    expect(client.post).toHaveBeenLastCalledWith('/agent/api/engines/codex/sign-in', {
      force: true,
    })

    expect(await getEngineSignIn('codex')).toEqual(flow)
    expect(client.get).toHaveBeenCalledWith('/agent/api/engines/codex/sign-in')

    expect((await cancelEngineSignIn('codex')).state).toBe('cancelled')
    expect(client.delete).toHaveBeenCalledWith('/agent/api/engines/codex/sign-in')
  })

  it('signs an engine out', async () => {
    client.post.mockResolvedValue({
      data: { status: 'success', data: codexSnapshot({ signed_in: false }) },
    })

    expect((await signOutEngine('codex')).signed_in).toBe(false)
    expect(client.post).toHaveBeenCalledWith('/agent/api/engines/codex/sign-out', {})
  })
})

describe('engineErrorMessage', () => {
  it("uses the server's sentence", () => {
    const error = {
      response: { data: { status: 'error', message: 'Update Codex on the server.' } },
    }
    expect(engineErrorMessage(error, 'fallback')).toBe('Update Codex on the server.')
  })

  it('never shows a transport error or a status code', () => {
    const error = Object.assign(new Error('Request failed with status code 500'), {
      response: { status: 500, data: '<html>' },
    })
    expect(engineErrorMessage(error, 'Codex could not be signed out.')).toBe(
      'Codex could not be signed out.'
    )
    expect(engineErrorMessage(undefined, 'fallback')).toBe('fallback')
  })
})

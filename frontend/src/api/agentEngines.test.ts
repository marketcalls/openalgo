import { beforeEach, describe, expect, it, vi } from 'vitest'
import { codexSnapshot, listing, signInFlow } from '@/test/engineFixtures'
import {
  cancelEngineSignIn,
  engineErrorMessage,
  getEngineSignIn,
  getEngines,
  refreshEngines,
  signOutEngine,
  startEngineSignIn,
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

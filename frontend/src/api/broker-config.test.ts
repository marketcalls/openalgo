import { afterEach, describe, expect, it, vi } from 'vitest'
import { BrokerConfigError, brokerConfigApi } from './broker-config'

// The broker pages read OpenAlgo's answers through this module. The server
// refuses a signed-out request that asks for JSON with 401 and sends any other
// to the login page, so every request here must ask for JSON, and an answer
// that is not JSON must come back as an error the page can show.

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const sentHeaders = (fetchMock: ReturnType<typeof vi.fn>, url: string) => {
  const call = fetchMock.mock.calls.find(([called]) => called === url)
  if (!call) throw new Error(`no request to ${url}`)
  return new Headers((call[1] as RequestInit | undefined)?.headers)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('brokerConfigApi', () => {
  it('asks for a JSON answer when it reads the broker list', async () => {
    const fetchMock = vi.fn(async () =>
      json({ status: 'success', data: { brokers: [], logged_in: null, switch_refusal: null } })
    )
    vi.stubGlobal('fetch', fetchMock)

    await brokerConfigApi.list()

    expect(sentHeaders(fetchMock, '/api/broker/list').get('Accept')).toBe('application/json')
  })

  it('keeps the CSRF token on a save while asking for a JSON answer', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === '/auth/csrf-token'
        ? json({ csrf_token: 'tok' })
        : json({ status: 'success', message: 'Saved.' })
    )
    vi.stubGlobal('fetch', fetchMock)

    await brokerConfigApi.save('zerodha', { api_key: 'key' })

    const headers = sentHeaders(fetchMock, '/api/broker/credentials/zerodha')
    expect(headers.get('X-CSRFToken')).toBe('tok')
    expect(headers.get('Content-Type')).toBe('application/json')
    expect(headers.get('Accept')).toBe('application/json')
  })

  it('refuses with the 401 when the sign-in has ended', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        json(
          {
            status: 'error',
            error: 'session_expired',
            message: 'Your session has expired. Please log in again.',
          },
          401
        )
      )
    )

    const error = await brokerConfigApi.list().catch((e: unknown) => e)

    expect(error).toBeInstanceOf(BrokerConfigError)
    expect(error).toMatchObject({
      status: 401,
      message: 'Your session has expired. Please log in again.',
    })
  })

  it('reports an answer that is not JSON as an error, never as a broker list', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('<!doctype html><title>Sign in</title>', {
            status: 200,
            headers: { 'Content-Type': 'text/html' },
          })
      )
    )

    const error = await brokerConfigApi.list().catch((e: unknown) => e)

    expect(error).toBeInstanceOf(BrokerConfigError)
    expect(error).toMatchObject({
      status: 200,
      message: 'OpenAlgo sent an answer this page could not read. Reload the page and try again.',
    })
  })
})

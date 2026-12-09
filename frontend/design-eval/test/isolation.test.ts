import { get } from 'node:http'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { type FixtureSet, fixtureKey, type RenderPlan, reply } from '../fixtures/responder.ts'
import { FONT_ROUTE, fontFile, pinnedFontCss } from '../run/fonts.ts'
import { type BuildServer, buildFile, startBuildServer } from '../server/serve.ts'

const fixtures: FixtureSet = {
  sessions: {
    broker: { status: 'success', logged_in: true },
    user: { status: 'success' },
    anonymous: { status: 'error' },
  },
  endpoints: {
    'POST /api/v1/positionbook': {
      loaded: { status: 'success', data: [{ symbol: 'SBIN' }] },
      empty: { status: 'success', data: [] },
    },
    'GET /api/strategy/*/details': { loaded: { status: 'success', data: { id: 1 } } },
    'GET /api/broker/capabilities': { boot: true, loaded: { status: 'success', data: {} } },
  },
  errorBody: { status: 'error', message: 'did not answer' },
}

const APP = 'http://127.0.0.1:41234'
const plan = (state: RenderPlan['state']): RenderPlan => ({
  appOrigin: APP,
  session: 'broker',
  state,
  dataKeys: ['POST /api/v1/positionbook'],
})
const request = (method: string, url: string, isDocument = false) => ({ method, url, isDocument })

describe('the fake backend', () => {
  it('refuses every other origin, a live OpenAlgo on port 5000 included', () => {
    for (const url of [
      'http://127.0.0.1:5000/api/v1/positionbook',
      'http://localhost:5000/auth/session-status',
      'ws://127.0.0.1:8765/',
      'https://api.kite.trade/orders',
      'http://127.0.0.1:41235/',
    ]) {
      expect(reply(fixtures, request('GET', url), plan('loaded'))).toEqual({ kind: 'abort' })
    }
  })

  it('serves the page and its build files, and closes the socket.io channel', () => {
    expect(reply(fixtures, request('GET', `${APP}/positions`, true), plan('loaded')).kind).toBe(
      'continue'
    )
    expect(reply(fixtures, request('GET', `${APP}/assets/index-abc.js`), plan('loaded')).kind).toBe(
      'continue'
    )
    expect(reply(fixtures, request('GET', `${APP}/socket.io/?EIO=4`), plan('loaded')).kind).toBe(
      'abort'
    )
  })

  it('answers the session from the plan', () => {
    expect(
      reply(fixtures, request('GET', `${APP}/auth/session-status`), plan('loaded'))
    ).toMatchObject({
      kind: 'json',
      body: { logged_in: true },
    })
  })

  it('gives the page state only to the reads that carry it', () => {
    const positions = request('POST', `${APP}/api/v1/positionbook`)
    expect(reply(fixtures, positions, plan('loaded'))).toMatchObject({
      kind: 'json',
      body: { data: [{ symbol: 'SBIN' }] },
    })
    expect(reply(fixtures, positions, plan('empty'))).toMatchObject({
      kind: 'json',
      body: { data: [] },
    })
    expect(reply(fixtures, positions, plan('loading'))).toEqual({ kind: 'hold' })
    expect(reply(fixtures, positions, plan('error'))).toMatchObject({ kind: 'json', status: 500 })
    const other = request('GET', `${APP}/api/strategy/7/details`)
    expect(reply(fixtures, other, plan('error'))).toMatchObject({
      kind: 'json',
      status: 200,
      key: 'GET /api/strategy/*/details',
    })
  })

  it('holds every read with a fixture while the plan holds data, and answers the rest', () => {
    const held = { ...plan('loaded'), holdData: true }
    expect(reply(fixtures, request('GET', `${APP}/api/strategy/7/details`), held)).toEqual({
      kind: 'hold',
    })
    expect(reply(fixtures, request('GET', `${APP}/auth/session-status`), held).kind).toBe('json')
    expect(reply(fixtures, request('GET', `${APP}/api/broker/capabilities`), held).kind).toBe(
      'json'
    )
    expect(reply(fixtures, request('GET', `${APP}/api/unknown`), held).kind).toBe('json')
  })

  it('marks a read with no fixture as unmocked', () => {
    const answer = reply(fixtures, request('GET', `${APP}/api/unknown`), plan('loaded'))
    expect(answer).toEqual({ kind: 'json', status: 200, body: { status: 'success', data: [] } })
  })

  it('matches a star against exactly one segment', () => {
    expect(fixtureKey(fixtures.endpoints, 'get', '/api/strategy/1/details')).toBe(
      'GET /api/strategy/*/details'
    )
    expect(fixtureKey(fixtures.endpoints, 'GET', '/api/strategy/1/2/details')).toBeUndefined()
  })
})

describe('the build server', () => {
  let server: BuildServer
  let root: string

  beforeAll(async () => {
    root = mkdtempSync(join(tmpdir(), 'design-eval-'))
    writeFileSync(join(root, 'index.html'), '<!doctype html><title>app</title>')
    server = await startBuildServer(root)
  })

  afterAll(() => server.close())

  const fetchText = (path: string) =>
    new Promise<{ status: number; body: string }>((resolve, reject) => {
      get(`${server.origin}${path}`, (response) => {
        let body = ''
        response.on('data', (chunk) => {
          body += chunk
        })
        response.on('end', () => resolve({ status: response.statusCode ?? 0, body }))
      }).on('error', reject)
    })

  it('binds a free loopback port, never 5000', () => {
    expect(server.origin).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
    expect(server.port).not.toBe(5000)
    expect(server.port).toBeGreaterThan(0)
  })

  it('answers a route with the app and a data path with 404', async () => {
    expect(await fetchText('/positions')).toMatchObject({
      status: 200,
      body: expect.stringContaining('<title>app'),
    })
    expect((await fetchText('/api/v1/positionbook.json')).status).toBe(404)
    expect(buildFile(root, '/%2e%2e/%2e%2e/index.html')).toBeUndefined()
    expect(buildFile(root, '/index.html')).toBe(join(root, 'index.html'))
  })
})

describe('the pinned fonts', () => {
  it('serve only the four DejaVu faces, whatever the path asks for', () => {
    const folder = mkdtempSync(join(tmpdir(), 'design-eval-fonts-'))
    expect(fontFile(folder, `${FONT_ROUTE}DejaVuSans.ttf`)).toBe(join(folder, 'DejaVuSans.ttf'))
    expect(fontFile(folder, `${FONT_ROUTE}../../.env`)).toBeUndefined()
    expect(fontFile(folder, `${FONT_ROUTE}Arial.ttf`)).toBeUndefined()
  })

  it('put DejaVu first in both of the theme font stacks', () => {
    const css = pinnedFontCss()
    expect(css).toMatch(/--font-sans: 'DesignEvalSans'/)
    expect(css).toMatch(/--font-mono: 'DesignEvalMono'/)
    expect(css.match(/@font-face/g)).toHaveLength(4)
  })
})

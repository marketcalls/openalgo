import { describe, expect, it } from 'vitest'
import type { RouteTable } from '../fixtures/load.ts'
import { aggregate } from '../run/aggregate.ts'
import { concreteUrl, planRenders, type RenderSpec, routeSlug } from '../run/plan.ts'
import type { RenderResult } from '../run/result.ts'
import type { RouteEntry } from '../static/routes.ts'

const routes: RouteEntry[] = [
  { path: '/', component: 'Home', layout: 'public' },
  { path: '/positions', component: 'Positions', layout: 'Layout' },
  { path: '/broker/:broker/totp', component: 'Totp', layout: 'public' },
  { path: '/old', component: 'Navigate', layout: 'Layout', redirectTo: '/positions' },
]
const table: RouteTable = {
  params: { broker: 'zerodha' },
  routes: {
    '/positions': {
      key: true,
      states: ['loaded', 'empty'],
      dataKeys: ['POST /api/v1/positionbook'],
    },
    '/broker/:broker/totp': { session: 'user' },
  },
}

describe('planRenders', () => {
  const renders = planRenders(routes, table, { scope: 'all' })

  it('renders every page in both themes and the key pages in each of their states', () => {
    expect(renders.map((render) => render.id)).toEqual([
      'home--light--loaded',
      'home--dark--loaded',
      'positions--light--loaded',
      'positions--light--empty',
      'positions--dark--loaded',
      'positions--dark--empty',
      'broker-broker-totp--light--loaded',
      'broker-broker-totp--dark--loaded',
    ])
  })

  it('fills parameters and picks who is signed in', () => {
    const totp = renders.find((render) => render.route === '/broker/:broker/totp')
    expect(totp).toMatchObject({
      url: '/broker/zerodha/totp',
      session: 'user',
      key: false,
      checkStates: false,
    })
    expect(renders.find((render) => render.route === '/')?.session).toBe('anonymous')
    expect(renders.find((render) => render.route === '/positions')).toMatchObject({
      session: 'broker',
      checkStates: true,
    })
  })

  it('narrows to the key pages or to named routes', () => {
    expect(planRenders(routes, table, { scope: 'key' }).every((render) => render.key)).toBe(true)
    expect(planRenders(routes, table, { scope: 'all', only: ['totp'] })).toHaveLength(2)
  })

  it('names routes safely', () => {
    expect(routeSlug('/')).toBe('home')
    expect(routeSlug('*')).toBe('not-found')
    expect(concreteUrl('/python/:id/edit/:tab?', { id: '7' })).toBe('/python/7/edit')
  })
})

describe('aggregate', () => {
  const spec = (route: string, key: boolean): RenderSpec => ({
    id: `${route}--light--loaded`,
    route,
    url: route,
    session: 'broker',
    theme: 'light',
    state: 'loaded',
    key,
    dataKeys: [],
    minRows: 0,
    baseline: false,
    optionChain: false,
    checkStates: false,
  })
  const render = (
    route: string,
    key: boolean,
    extra: Partial<RenderResult> = {}
  ): RenderResult => ({
    spec: spec(route, key),
    finalPath: route,
    redirected: false,
    boundary: false,
    measured: true,
    errors: [],
    unmocked: [],
    blocked: [],
    widths: [],
    violations: [],
    signatures: [],
    axe: [],
    shots: [],
    pinnedFonts: true,
    ms: 1000,
    ...extra,
  })
  const violation = {
    rule: 'layout.scroll' as const,
    sel: 'div',
    detail: 'wide',
    box: { x: 0, y: 0, w: 1, h: 1 },
    widths: [360],
  }

  it('counts each rule overall and on key pages, and lists what did not render', () => {
    const { results, flat } = aggregate([
      render('/positions', true, { violations: [violation], unmocked: ['GET /api/x'] }),
      render('/faq', false, {
        violations: [violation, { ...violation, sel: 'p' }],
        blocked: ['ws://127.0.0.1:9'],
      }),
      render('/leverage', false, { measured: false, redirected: true, finalPath: '/dashboard' }),
    ])
    expect(results.rules['layout.scroll']).toMatchObject({
      count: 3,
      keyCount: 1,
      keyRoutes: ['/positions'],
    })
    expect(results.rules['layout.scroll'].routes.sort()).toEqual(['/faq', '/positions'])
    expect(results.rules['contrast.text'].count).toBe(0)
    expect(results.renders).toMatchObject({
      planned: 3,
      measured: 2,
      redirected: [{ route: '/leverage', to: '/dashboard' }],
      unmocked: [{ endpoint: 'GET /api/x', routes: ['/positions'] }],
      blocked: ['ws://127.0.0.1:9'],
    })
    expect(flat).toHaveLength(3)
  })
})

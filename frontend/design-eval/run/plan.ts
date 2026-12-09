import type { RouteTable } from '../fixtures/load.ts'
import type { PageState, Session } from '../fixtures/responder.ts'
import type { RouteEntry } from '../static/routes.ts'

export type Theme = 'light' | 'dark'

export const THEMES: readonly Theme[] = ['light', 'dark']

/** One page load: a route in one theme and one data state, measured at every width. */
export interface RenderSpec {
  id: string
  route: string
  url: string
  session: Session
  theme: Theme
  state: PageState
  key: boolean
  dataKeys: string[]
  minRows: number
  baseline: boolean
  optionChain: boolean
  checkStates: boolean
}

export interface PlanOptions {
  /** `key` renders only the key pages. */
  scope: 'all' | 'key'
  /** Only routes whose path contains one of these. */
  only?: string[]
}

/** The address a route is opened at, its parameters filled from the table. */
export function concreteUrl(path: string, params: Record<string, string>): string {
  if (path === '*') return '/no-such-page'
  return path
    .replace(/\/:([a-zA-Z]+)\?/g, '')
    .replace(/:([a-zA-Z]+)/g, (_, name: string) => params[name] ?? name)
}

/** A file-name-safe name for a route. */
export function routeSlug(path: string): string {
  if (path === '/') return 'home'
  if (path === '*') return 'not-found'
  return (
    path
      .replace(/[:?*]/g, '')
      .replace(/[^a-zA-Z0-9]+/g, '-')
      .replace(/^-|-$/g, '')
      .toLowerCase() || 'route'
  )
}

/** Every render the suite makes: each page in both themes, and the key pages in all four data states. */
export function planRenders(
  routes: RouteEntry[],
  table: RouteTable,
  options: PlanOptions
): RenderSpec[] {
  const renders: RenderSpec[] = []
  for (const route of routes) {
    if (route.redirectTo) continue
    const plan = table.routes[route.path] ?? {}
    const key = plan.key === true
    if (options.scope === 'key' && !key) continue
    if (options.only && !options.only.some((part) => route.path.includes(part))) continue
    const states = plan.states ?? ['loaded']
    for (const theme of THEMES) {
      for (const state of states) {
        renders.push({
          id: `${routeSlug(route.path)}--${theme}--${state}`,
          route: route.path,
          url: plan.url ?? concreteUrl(route.path, table.params),
          session: plan.session ?? (route.layout === 'public' ? 'anonymous' : 'broker'),
          theme,
          state,
          key,
          dataKeys: plan.dataKeys ?? [],
          minRows: plan.minRows ?? 0,
          baseline: plan.baseline === true,
          optionChain: route.path === '/optionchain',
          checkStates: states.length > 1,
        })
      }
    }
  }
  return renders
}

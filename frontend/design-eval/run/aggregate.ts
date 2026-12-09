import { type ComponentIndex, ownerFiles } from './components.ts'
import { type Drift, signatureDrift } from '../measure/signature.ts'
import { RULES, type Rule } from '../measure/standard.ts'
import type { StaticAudit } from '../static/audit.ts'
import type { AxeFinding, RenderResult, RenderViolation, VisualCheck } from './result.ts'

export interface Example {
  route: string
  theme: string
  state: string
  sel: string
  /** The app components that rendered it, nearest first, the page last. */
  owners: string[]
  /** The source file of each owner, in the same order. */
  files: string[]
  detail: string
  widths: number[]
}

export interface RuleTally {
  count: number
  keyCount: number
  routes: string[]
  keyRoutes: string[]
  examples: Example[]
}

export interface StaticSummary {
  totals: StaticAudit['totals']
  pagesReadingData: number
  missingLoading: number
  missingEmpty: number
  missingError: number
  missingRetry: number
  toastErrorOnly: number
}

export interface Results {
  version: 1
  renders: {
    planned: number
    measured: number
    redirected: { route: string; to: string }[]
    boundaries: string[]
    unfinished: string[]
    pageErrors: { route: string; message: string }[]
    unmocked: { endpoint: string; routes: string[] }[]
    blocked: string[]
    ms: { total: number; max: number; mean: number }
    /** Every render laid out in the pinned DejaVu faces, so its layout counts hold on any machine. */
    pinnedFonts: boolean
  }
  rules: Record<Rule, RuleTally>
  axe: { route: string; theme: string; findings: AxeFinding[] }[]
  visual: (VisualCheck & { route: string })[]
  /** Outlined screenshots by `route theme state`, as file names in the shots folder. */
  shots: Record<string, string[]>
  gallery: { route: string; theme: string; file: string }[]
  static?: StaticSummary
}

const EXAMPLES = 25

/** One line per violation, for the full list next to results.json. */
export interface FlatViolation extends Example {
  rule: Rule
  key: boolean
}

function where(
  owners: string[] | undefined,
  index: ComponentIndex | undefined
): Pick<Example, 'owners' | 'files'> {
  const names = owners ?? []
  return { owners: names, files: index ? ownerFiles(index, names) : [] }
}

function flatten(
  renders: RenderResult[],
  drift: Drift[],
  index: ComponentIndex | undefined
): FlatViolation[] {
  const flat: FlatViolation[] = []
  for (const render of renders) {
    const { route, theme, state, key } = render.spec
    for (const item of render.violations as RenderViolation[]) {
      flat.push({
        rule: item.rule,
        key,
        route,
        theme,
        state,
        sel: item.sel,
        ...where(item.owners, index),
        detail: item.detail,
        widths: item.widths,
      })
    }
  }
  const keyRoutes = new Set(
    renders.filter((render) => render.spec.key).map((render) => render.spec.route)
  )
  for (const item of drift) {
    flat.push({
      rule: item.rule,
      key: keyRoutes.has(item.route),
      route: item.route,
      theme: item.theme,
      state: item.state,
      sel: item.sel,
      ...where(item.owners, index),
      detail: item.detail,
      widths: [item.width],
    })
  }
  return flat
}

function tally(flat: FlatViolation[]): Record<Rule, RuleTally> {
  const rules = Object.fromEntries(
    RULES.map((rule) => [rule, { count: 0, keyCount: 0, routes: [], keyRoutes: [], examples: [] }])
  ) as unknown as Record<Rule, RuleTally>
  const ordered = [...flat].sort((a, b) => Number(b.key) - Number(a.key))
  for (const item of ordered) {
    const entry = rules[item.rule]
    entry.count++
    if (!entry.routes.includes(item.route)) entry.routes.push(item.route)
    if (item.key) {
      entry.keyCount++
      if (!entry.keyRoutes.includes(item.route)) entry.keyRoutes.push(item.route)
    }
    if (entry.examples.length < EXAMPLES) {
      const { rule: _rule, key: _key, ...example } = item
      entry.examples.push(example)
    }
  }
  return rules
}

function summariseStatic(audit: StaticAudit): StaticSummary {
  const reading = audit.routesReport.filter((route) => route.states.readsData)
  return {
    totals: audit.totals,
    pagesReadingData: reading.length,
    missingLoading: reading.filter((route) => !route.states.loading).length,
    missingEmpty: reading.filter((route) => !route.states.empty).length,
    missingError: reading.filter((route) => !route.states.error).length,
    missingRetry: reading.filter((route) => !route.states.retry).length,
    toastErrorOnly: audit.routesReport.filter((route) => route.states.toastErrorOnly).length,
  }
}

/** Folds every render's findings into one result, signature drift across pages included. */
export function aggregate(
  renders: RenderResult[],
  audit?: StaticAudit,
  index?: ComponentIndex
): { results: Results; flat: FlatViolation[] } {
  const drift = signatureDrift(renders.flatMap((render) => render.signatures))
  const flat = flatten(renders, drift, index)
  const unmocked = new Map<string, Set<string>>()
  for (const render of renders) {
    for (const endpoint of render.unmocked) {
      const routes = unmocked.get(endpoint) ?? new Set<string>()
      routes.add(render.spec.route)
      unmocked.set(endpoint, routes)
    }
  }
  const unique = <T>(items: T[]) => [...new Set(items)]
  const times = renders.map((render) => render.ms)
  const total = times.reduce((sum, ms) => sum + ms, 0)
  const results: Results = {
    version: 1,
    renders: {
      planned: renders.length,
      pinnedFonts: renders.every((render) => render.pinnedFonts),
      measured: renders.filter((render) => render.measured).length,
      redirected: unique(
        renders
          .filter((render) => render.redirected)
          .map((render) => `${render.spec.route}\n${render.finalPath}`)
      ).map((pair) => {
        const [route, to] = pair.split('\n')
        return { route, to }
      }),
      boundaries: unique(
        renders.filter((render) => render.boundary).map((render) => render.spec.route)
      ),
      unfinished: renders
        .filter((render) => !render.measured && !render.redirected && !render.boundary)
        .map((render) => render.spec.id),
      pageErrors: renders.flatMap((render) =>
        render.errors.slice(0, 1).map((message) => ({ route: render.spec.id, message }))
      ),
      unmocked: [...unmocked.entries()]
        .map(([endpoint, routes]) => ({ endpoint, routes: [...routes].sort() }))
        .sort((a, b) => a.endpoint.localeCompare(b.endpoint)),
      blocked: unique(renders.flatMap((render) => render.blocked)).sort(),
      ms: {
        total,
        max: Math.max(0, ...times),
        mean: renders.length ? Math.round(total / renders.length) : 0,
      },
    },
    rules: tally(flat),
    axe: renders
      .filter((render) => render.axe.length > 0)
      .map((render) => ({
        route: render.spec.route,
        theme: render.spec.theme,
        findings: render.axe,
      })),
    visual: renders.flatMap((render) =>
      render.visual.map((check) => ({ ...check, route: render.spec.route }))
    ),
    shots: Object.fromEntries(
      renders
        .filter((render) => render.shots.length > 0)
        .map((render) => [
          `${render.spec.route} ${render.spec.theme} ${render.spec.state}`,
          render.shots,
        ])
    ),
    gallery: renders.flatMap((render) =>
      render.gallery
        ? [{ route: render.spec.route, theme: render.spec.theme, file: render.gallery }]
        : []
    ),
    static: audit ? summariseStatic(audit) : undefined,
  }
  return { results, flat }
}

import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { fileViolations, type Standard, sumViolations, type Violations } from './metrics.ts'
import { parseRoutes, type RouteEntry } from './routes.ts'
import { type FileFacts, scanSource } from './scan.ts'

const here = dirname(fileURLToPath(import.meta.url))
const frontend = resolve(here, '..', '..')
const src = join(frontend, 'src')
const standard = JSON.parse(
  readFileSync(join(here, '..', 'standard.json'), 'utf-8')
) as Standard & {
  semanticColours: string[]
}
const semantic = new Set(standard.semanticColours)

const GENERATED = new Set(['lib/trading/chromeIcons.ts', 'lib/trading/drawingToolMetadata.ts'])
const SHARED_PREFIXES = ['components/ui/', 'components/layout/']
const UI_PREFIXES = ['pages/', 'components/']

function listSources(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) {
      if (entry !== 'test') listSources(full, out)
      continue
    }
    if (!/\.(ts|tsx)$/.test(entry) || /\.(test|spec)\.tsx?$/.test(entry) || entry.endsWith('.d.ts'))
      continue
    out.push(full)
  }
  return out
}

function srcPath(full: string): string {
  return relative(src, full).replaceAll('\\', '/')
}

function resolveImport(
  fromFile: string,
  specifier: string,
  known: Set<string>
): string | undefined {
  let base: string
  if (specifier.startsWith('@/')) base = specifier.slice(2)
  else if (specifier.startsWith('.'))
    base = srcPath(resolve(dirname(join(src, fromFile)), specifier))
  else return undefined
  for (const candidate of [
    base,
    `${base}.ts`,
    `${base}.tsx`,
    `${base}/index.ts`,
    `${base}/index.tsx`,
  ]) {
    if (known.has(candidate)) return candidate
  }
  return undefined
}

function closure(entry: string, facts: Map<string, FileFacts>, known: Set<string>): string[] {
  const seen = new Set<string>()
  const queue = [entry]
  while (queue.length > 0) {
    const file = queue.pop() as string
    if (seen.has(file)) continue
    seen.add(file)
    for (const specifier of facts.get(file)?.imports ?? []) {
      const target = resolveImport(file, specifier, known)
      if (!target || seen.has(target)) continue
      if (SHARED_PREFIXES.some((prefix) => target.startsWith(prefix))) continue
      if (target.startsWith('pages/') && target !== entry && !target.startsWith(dirname(entry)))
        continue
      queue.push(target)
    }
  }
  return [...seen].sort()
}

/**
 * The modules that draw a page: its pages and components, and the library
 * modules they import directly (a tile registry, a column formatter). Library
 * code reached only through other library code (the chart terminal's theme,
 * pulled in by a symbol link) is not drawn by the page.
 */
function uiModules(members: string[], facts: Map<string, FileFacts>, known: Set<string>): string[] {
  const ui = members.filter((file) => UI_PREFIXES.some((prefix) => file.startsWith(prefix)))
  const direct = new Set(ui)
  for (const file of ui) {
    for (const specifier of facts.get(file)?.imports ?? []) {
      const target = resolveImport(file, specifier, known)
      if (target?.startsWith('lib/') && members.includes(target)) direct.add(target)
    }
  }
  return [...direct].sort()
}

interface RouteReport {
  path: string
  component: string
  layout: RouteEntry['layout']
  files: string[]
  violations: Violations
  states: {
    loading: boolean
    empty: boolean
    error: boolean
    retry: boolean
    toastErrorOnly: boolean
    readsData: boolean
  }
}

/** Every source-level count the static audit reads from frontend/src, per file, per route and in total. */
export function runAudit() {
  const files = listSources(src)
    .map(srcPath)
    .filter((file) => !GENERATED.has(file))
  const known = new Set(files)
  const facts = new Map<string, FileFacts>()
  for (const file of files) {
    facts.set(file, scanSource(file, readFileSync(join(src, file), 'utf-8'), semantic))
  }

  const routes = parseRoutes(readFileSync(join(src, 'App.tsx'), 'utf-8'))
  const routeReports: RouteReport[] = []
  for (const route of routes) {
    if (!route.module) continue
    const entry = resolveImport('App.tsx', route.module, known)
    if (!entry) continue
    const members = closure(entry, facts, known)
    const display = standard.displayRoutes.includes(route.path)
    const uiMembers = uiModules(members, facts, known)
    const memberFacts = uiMembers.map((file) => facts.get(file) as FileFacts)
    const markers = members.map((file) => (facts.get(file) as FileFacts).stateMarkers)
    const error = markers.some((item) => item.error)
    routeReports.push({
      path: route.path,
      component: route.component,
      layout: route.layout,
      files: uiMembers,
      violations: sumViolations(memberFacts.map((item) => fileViolations(item, standard, display))),
      states: {
        loading: markers.some((item) => item.loading),
        empty: markers.some((item) => item.empty),
        error,
        retry: markers.some((item) => item.retry),
        toastErrorOnly: !error && markers.some((item) => item.toastError),
        readsData: markers.some((item) => item.readsData),
      },
    })
  }

  const displayFiles = new Set(
    routeReports
      .filter((route) => standard.displayRoutes.includes(route.path))
      .flatMap((route) => route.files)
  )
  const fileReports = files.map((file) => {
    const item = facts.get(file) as FileFacts
    return {
      file,
      violations: fileViolations(item, standard, displayFiles.has(file)),
      tables: item.tables,
      tabularNums: item.tabularNums,
      colourBySign: item.colourBySign,
      explicitSign: item.explicitSign,
      rawButtons: item.rawButtons,
      nonSemanticClickables: item.nonSemanticClickables,
      sharedButtons: item.sharedButtons,
    }
  })

  const distribution = (pick: (facts: FileFacts) => string[]): Record<string, number> => {
    const counts: Record<string, number> = {}
    for (const item of facts.values())
      for (const key of pick(item)) counts[key] = (counts[key] ?? 0) + 1
    return Object.fromEntries(Object.entries(counts).sort((a, b) => b[1] - a[1]))
  }
  const ofKind = (kind: string) => (item: FileFacts) =>
    item.utilities
      .filter((utility) => utility.kind === kind)
      .map((utility) => utility.base.replace(/^-/, ''))

  const report = {
    generatedFrom: 'frontend/src',
    files: files.length,
    routes: routes.length,
    pagesScanned: routeReports.length,
    redirects: routes
      .filter((route) => route.redirectTo)
      .map((route) => `${route.path} -> ${route.redirectTo}`),
    totals: sumViolations(fileReports.map((item) => item.violations)),
    distributions: {
      fontSize: distribution(ofKind('fontSize')),
      fontWeight: distribution(ofKind('fontWeight')),
      fontFamily: distribution(ofKind('fontFamily')),
      lineHeight: distribution(ofKind('lineHeight')),
      radius: distribution(ofKind('radius')),
      shadow: distribution(ofKind('shadow')),
      zIndex: distribution(ofKind('zIndex')),
      motion: distribution(ofKind('motion')),
      spacingPx: distribution((item) =>
        item.utilities
          .filter((u) => u.kind === 'spacing')
          .map((u) => `${Math.abs(u.px ?? Number.NaN)}`)
      ),
      tokenColours: distribution((item) =>
        item.utilities.filter((u) => u.colour?.source === 'token').map((u) => u.colour?.name ?? '')
      ),
      paletteHues: distribution((item) =>
        item.utilities.filter((u) => u.colour?.source === 'palette').map((u) => u.colour?.hue ?? '')
      ),
      paletteClasses: distribution((item) =>
        item.utilities.filter((u) => u.colour?.source === 'palette').map((u) => u.base)
      ),
      arbitraryColours: distribution((item) =>
        item.utilities.filter((u) => u.colour?.source === 'arbitrary').map((u) => u.base)
      ),
      hexColours: distribution((item) => item.hexColours.map((hex) => hex.toLowerCase())),
      arbitraryUtilities: distribution((item) =>
        item.utilities.filter((u) => u.arbitrary).map((u) => u.base)
      ),
      iconSizePx: distribution((item) => item.icons.map((icon) => `${icon.sizePx ?? 'unset'}`)),
      iconStroke: distribution((item) =>
        item.icons
          .filter((icon) => icon.strokeWidth !== undefined)
          .map((icon) => `${icon.strokeWidth}`)
      ),
      iconLibraries: distribution((item) => item.iconLibraries),
      inlineStyle: distribution((item) => item.inlineStyleProps),
      componentVariants: distribution((item) =>
        item.variantUses.map((use) => `${use.component} variant=${use.variant} size=${use.size}`)
      ),
      componentFiles: distribution((item) => [
        ...new Set(item.variantUses.map((use) => use.component)),
      ]),
    },
    routesReport: routeReports,
    filesReport: fileReports,
  }
  return report
}

export type StaticAudit = ReturnType<typeof runAudit>

/** Writes static-audit.json into a folder, the suite's reports folder unless another is named. */
export function writeAudit(out: string = join(here, '..', 'reports')): StaticAudit {
  const report = runAudit()
  if (!existsSync(out)) mkdirSync(out, { recursive: true })
  writeFileSync(join(out, 'static-audit.json'), `${JSON.stringify(report, null, 2)}\n`)
  return report
}

if (import.meta.main) {
  const report = writeAudit(process.argv[2])
  const { files, routes, totals } = report
  process.stdout.write(`${JSON.stringify({ files, routes, totals }, null, 2)}\n`)
}

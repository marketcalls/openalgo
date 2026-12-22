/**
 * Fail a build whose chunk count or agent view runtime grew past its budget.
 *
 * Run from `frontend/` after `npm run build`, or on any other build folder:
 *
 *     node scripts/check-bundle-budget.mjs [dist]
 *
 * Three numbers are held. The count of JavaScript chunks, which an icon map
 * loaded one chunk per icon once pushed past 2,000 (lucide-react 0.563). And the gzipped size of
 * the chunks that hold the agent's view runtime (OpenUI's renderer, its
 * Intelligent UI library and the view components), which a page fetches only
 * once a chat draws a view. And the gzipped size of the dashboard library's
 * chunks, which it fetches only for a data view or a view rooted at Dashboard.
 */

import { readdir, readFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { gzipSync } from 'node:zlib'

const MAX_JS_CHUNKS = 450
const MAX_VIEW_RUNTIME_GZIP_KB = 540
const MAX_DASHBOARD_GZIP_KB = 260

/** A chunk belongs to the view runtime when it carries the library's class names. */
const VIEW_RUNTIME = /openui-(?:table|card|button|chart)/

/** A chunk belongs to the dashboard library when it styles that library's parts. */
const DASHBOARD_LIBRARY = /\.openui-dashboard-/

const dist = resolve(process.argv[2] ?? 'dist')
const assets = join(dist, 'assets')
const scripts = (await readdir(assets)).filter((name) => name.endsWith('.js'))

const sources = await Promise.all(
  scripts.map(async (name) => ({ name, source: await readFile(join(assets, name)) }))
)
const holding = (marker) => sources.filter(({ source }) => marker.test(source.toString('utf8')))
const gzippedKb = (chunks) =>
  Math.round(chunks.reduce((sum, { source }) => sum + gzipSync(source).length, 0) / 1024)

const dashboard = holding(DASHBOARD_LIBRARY)
const runtime = holding(VIEW_RUNTIME).filter((chunk) => !dashboard.includes(chunk))
const parts = [
  { what: 'view runtime', chunks: runtime, budget: MAX_VIEW_RUNTIME_GZIP_KB },
  { what: 'dashboard library', chunks: dashboard, budget: MAX_DASHBOARD_GZIP_KB },
].map((part) => ({ ...part, kb: gzippedKb(part.chunks) }))

console.log(`${scripts.length} JavaScript chunks (budget ${MAX_JS_CHUNKS})`)
for (const { what, chunks, budget, kb } of parts) {
  console.log(`The ${what}: ${kb} KB gzipped in ${chunks.length} chunks (budget ${budget} KB)`)
}

const problems = []
if (scripts.length > MAX_JS_CHUNKS) {
  problems.push(`${scripts.length} JavaScript chunks is over the budget of ${MAX_JS_CHUNKS}.`)
}
for (const { what, chunks, budget, kb } of parts) {
  if (chunks.length === 0) {
    problems.push(`No chunk holds the ${what}; the marker this check looks for has moved.`)
  }
  if (kb > budget) problems.push(`The ${what} is ${kb} KB gzipped, over ${budget} KB.`)
}
const STATIC_IMPORT = /(?:\bfrom|\bimport)\s*["']\.\/([^"']+)["']/g
const importsOf = new Map(
  sources.map(({ name, source }) => [
    name,
    [...source.toString('utf8').matchAll(STATIC_IMPORT)].map((found) => found[1]),
  ])
)
const dashboardNames = new Set(dashboard.map(({ name }) => name))
for (const { name } of runtime) {
  const loaded = new Set([name])
  for (const chunk of loaded) for (const next of importsOf.get(chunk) ?? []) loaded.add(next)
  const pulled = [...loaded].find((chunk) => dashboardNames.has(chunk))
  if (pulled) problems.push(`${name} loads the dashboard library (${pulled}) with every view.`)
}
if (problems.length > 0) {
  console.error(problems.join('\n'))
  process.exit(1)
}

/**
 * Fail a build whose chunk count or agent view runtime grew past its budget.
 *
 * Run from `frontend/` after `npm run build`, or on any other build folder:
 *
 *     node scripts/check-bundle-budget.mjs [dist]
 *
 * Two numbers are held. The count of JavaScript chunks, which an icon map
 * loaded one chunk per icon once pushed past 2,000 (lucide-react 0.563). And the gzipped size of
 * the chunks that hold the agent's view runtime (OpenUI's renderer, its
 * Intelligent UI library and the view components), which a page fetches only
 * once a chat draws a view.
 */

import { readdir, readFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { gzipSync } from 'node:zlib'

const MAX_JS_CHUNKS = 450
const MAX_VIEW_RUNTIME_GZIP_KB = 540

/** A chunk belongs to the view runtime when it carries the library's class names. */
const VIEW_RUNTIME = /openui-(?:table|card|button|chart)/

const dist = resolve(process.argv[2] ?? 'dist')
const assets = join(dist, 'assets')
const scripts = (await readdir(assets)).filter((name) => name.endsWith('.js'))

const sources = await Promise.all(
  scripts.map(async (name) => ({ name, source: await readFile(join(assets, name)) }))
)
const runtime = sources.filter(({ source }) => VIEW_RUNTIME.test(source.toString('utf8')))
const runtimeChunks = runtime.map(({ name }) => name)
const runtimeBytes = runtime.reduce((sum, { source }) => sum + gzipSync(source).length, 0)
const runtimeKb = Math.round(runtimeBytes / 1024)

console.log(`${scripts.length} JavaScript chunks (budget ${MAX_JS_CHUNKS})`)
console.log(
  `View runtime ${runtimeKb} KB gzipped in ${runtimeChunks.length} chunks (budget ${MAX_VIEW_RUNTIME_GZIP_KB} KB)`
)

const problems = []
if (scripts.length > MAX_JS_CHUNKS) {
  problems.push(`${scripts.length} JavaScript chunks is over the budget of ${MAX_JS_CHUNKS}.`)
}
if (runtimeChunks.length === 0) {
  problems.push('No chunk holds the view runtime; the marker this check looks for has moved.')
}
if (runtimeKb > MAX_VIEW_RUNTIME_GZIP_KB) {
  problems.push(`The view runtime is ${runtimeKb} KB gzipped, over ${MAX_VIEW_RUNTIME_GZIP_KB} KB.`)
}
if (problems.length > 0) {
  console.error(problems.join('\n'))
  process.exit(1)
}

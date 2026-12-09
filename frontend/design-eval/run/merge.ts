import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { StaticAudit } from '../static/audit.ts'
import { aggregate } from './aggregate.ts'
import { indexComponents } from './components.ts'
import type { RenderResult } from './result.ts'

/** The static audit a sharded run saves beside its renders, so the merge needs no build tools. */
export const AUDIT_FILE = 'audit.json'

/**
 * Folds every render file under `outDir/renders`, from one run or from all of
 * its shards, into `results.json` and `violations.jsonl`. Returns the summary
 * line, or undefined when there is nothing to merge.
 */
export function mergeRenders(
  outDir: string,
  audit: StaticAudit,
  frontend: string
): string | undefined {
  const folder = join(outDir, 'renders')
  if (!existsSync(folder)) return undefined
  const renders = readdirSync(folder)
    .filter((name) => name.endsWith('.json'))
    .sort()
    .map((name) => JSON.parse(readFileSync(join(folder, name), 'utf-8')) as RenderResult)
  const { results, flat } = aggregate(renders, audit, indexComponents(frontend))
  writeFileSync(join(outDir, 'results.json'), `${JSON.stringify(results, null, 2)}\n`)
  writeFileSync(
    join(outDir, 'violations.jsonl'),
    flat.map((item) => JSON.stringify(item)).join('\n')
  )
  const counts = Object.entries(results.rules)
    .filter(([, tally]) => tally.count > 0)
    .map(([rule, tally]) => `${rule}=${tally.count}`)
  return `design-eval: ${results.renders.measured}/${results.renders.planned} renders measured; ${counts.join(' ')}`
}

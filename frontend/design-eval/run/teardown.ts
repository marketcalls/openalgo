import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { runAudit } from '../static/audit.ts'
import { aggregate } from './aggregate.ts'
import { indexComponents } from './components.ts'
import { FRONTEND, OUT_DIR } from './render.ts'
import type { RenderResult } from './result.ts'

export default function teardown(): void {
  const folder = join(OUT_DIR, 'renders')
  if (!existsSync(folder)) return
  const renders = readdirSync(folder)
    .filter((name) => name.endsWith('.json'))
    .sort()
    .map((name) => JSON.parse(readFileSync(join(folder, name), 'utf-8')) as RenderResult)
  const { results, flat } = aggregate(renders, runAudit(), indexComponents(FRONTEND))
  writeFileSync(join(OUT_DIR, 'results.json'), `${JSON.stringify(results, null, 2)}\n`)
  writeFileSync(
    join(OUT_DIR, 'violations.jsonl'),
    flat.map((item) => JSON.stringify(item)).join('\n')
  )
  const counts = Object.entries(results.rules)
    .filter(([, tally]) => tally.count > 0)
    .map(([rule, tally]) => `${rule}=${tally.count}`)
  process.stdout.write(
    `design-eval: ${results.renders.measured}/${results.renders.planned} renders measured; ${counts.join(' ')}\n`
  )
}

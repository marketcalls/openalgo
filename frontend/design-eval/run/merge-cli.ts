import { existsSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import type { StaticAudit } from '../static/audit.ts'
import { AUDIT_FILE, mergeRenders } from './merge.ts'

const frontend = join(import.meta.dirname, '..', '..')
const outDir = resolve(
  process.argv[2] ?? process.env.DESIGN_EVAL_OUT ?? join(frontend, 'design-eval', 'reports', 'run')
)
const auditFile = join(outDir, AUDIT_FILE)
const audit: StaticAudit = existsSync(auditFile)
  ? JSON.parse(readFileSync(auditFile, 'utf-8'))
  : (await import('../static/audit.ts')).runAudit()
const summary = mergeRenders(outDir, audit, frontend)
if (!summary) {
  process.stderr.write(`no renders under ${join(outDir, 'renders')}: run the browser pass first\n`)
  process.exit(1)
}
process.stdout.write(`${summary}\n`)

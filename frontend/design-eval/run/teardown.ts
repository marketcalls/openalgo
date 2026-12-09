import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import type { FullConfig } from '@playwright/test'
import { runAudit } from '../static/audit.ts'
import { AUDIT_FILE, mergeRenders } from './merge.ts'
import { FRONTEND, OUT_DIR } from './render.ts'

/**
 * Merges the run's renders into its results. A shard of a sharded run only
 * keeps its renders, the first shard also the static audit, and
 * `npm run design:merge` folds all shards together afterwards.
 */
export default function teardown(config: FullConfig): void {
  const shard = config.shard
  if (shard && shard.total > 1) {
    if (shard.current === 1) {
      mkdirSync(OUT_DIR, { recursive: true })
      writeFileSync(join(OUT_DIR, AUDIT_FILE), JSON.stringify(runAudit()))
    }
    process.stdout.write(
      `design-eval: shard ${shard.current} of ${shard.total} rendered; merge the shards with npm run design:merge\n`
    )
    return
  }
  const summary = mergeRenders(OUT_DIR, runAudit(), FRONTEND)
  if (summary) process.stdout.write(`${summary}\n`)
}

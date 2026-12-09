import { rmSync } from 'node:fs'
import { join } from 'node:path'
import { startBuildServer } from '../server/serve.ts'
import { OUT_DIR } from './render.ts'

export const APP_ORIGIN_ENV = 'DESIGN_EVAL_APP_ORIGIN'

/** Clears the last run's output and starts the one build server every worker loads pages from. */
export default async function setup(): Promise<() => Promise<void>> {
  for (const name of ['renders', 'shots', 'results.json', 'violations.jsonl']) {
    rmSync(join(OUT_DIR, name), { recursive: true, force: true })
  }
  const server = await startBuildServer()
  process.env[APP_ORIGIN_ENV] = server.origin
  return server.close
}

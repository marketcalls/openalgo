import { existsSync, readdirSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { startBuildServer } from '../server/serve.ts'
import { AUDIT_FILE } from './merge.ts'
import { OUT_DIR, SHOTS_DIR } from './render.ts'

export const APP_ORIGIN_ENV = 'DESIGN_EVAL_APP_ORIGIN'

function removePictures(folder: string): void {
  if (!existsSync(folder)) return
  for (const name of readdirSync(folder)) {
    if (name.endsWith('.jpg')) rmSync(join(folder, name), { force: true })
  }
}

/** Clears the last run's output and starts the one build server every worker loads pages from. */
export default async function setup(): Promise<() => Promise<void>> {
  for (const name of ['renders', 'results.json', 'violations.jsonl', AUDIT_FILE]) {
    rmSync(join(OUT_DIR, name), { recursive: true, force: true })
  }
  removePictures(SHOTS_DIR)
  removePictures(join(SHOTS_DIR, 'gallery'))
  const server = await startBuildServer()
  process.env[APP_ORIGIN_ENV] = server.origin
  return server.close
}

/**
 * Write the view guide and the component names the backend reads.
 *
 * Run from `frontend/`, after `python -m services.agent.views` has written the
 * view reads:
 *
 *     node scripts/generate-openui-prompt.mjs
 *
 * Both files are generated from `src/lib/agent/openuiViews.ts`, the library
 * the browser renders with, so the guide cannot describe a component the
 * renderer does not have. Node strips the TypeScript types on import.
 */

import { readFile, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  AGENT_UI_COMPONENTS_PATH,
  AGENT_UI_PROMPT_PATH,
  buildAgentUiPrompt,
  renderAgentUiComponentsFile,
  renderAgentUiPromptFile,
  VIEW_REGISTRY_PATH,
} from '../src/lib/agent/openuiLibrary.ts'
import { FORBIDDEN_GUIDE_TEXT } from '../src/lib/agent/openuiViews.ts'

// @openuidev/lang-core 1.x reports prompt generation and parses to its
// PostHog host from Node when OPENUI_RUNTIME_TELEMETRY_ENABLED is set; this
// flag turns that off whatever the environment says.
process.env.OPENUI_TELEMETRY_DISABLED = '1'

const scriptDir = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(scriptDir, '..', '..')
const registry = JSON.parse(await readFile(join(repoRoot, VIEW_REGISTRY_PATH), 'utf8'))

const guide = buildAgentUiPrompt(registry)
const problems = guide
  .split('\n')
  .filter((line) => FORBIDDEN_GUIDE_TEXT.test(line) || /\bundefined\(/.test(line))
if (problems.length > 0) {
  console.error(`The guide still holds text a view must not be taught:\n${problems.join('\n')}`)
  process.exit(1)
}

await writeFile(join(repoRoot, AGENT_UI_PROMPT_PATH), renderAgentUiPromptFile(registry), 'utf8')
await writeFile(join(repoRoot, AGENT_UI_COMPONENTS_PATH), renderAgentUiComponentsFile(), 'utf8')
console.log(`Wrote ${AGENT_UI_PROMPT_PATH} (${guide.length} chars) and ${AGENT_UI_COMPONENTS_PATH}`)

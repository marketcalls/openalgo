/**
 * Write the view guides, the core every prompt carries, and the component names
 * and parameters the backend reads.
 *
 * Run from `frontend/`, after `python -m services.agent.views` has written the
 * view reads:
 *
 *     node scripts/generate-openui-prompt.mjs
 *
 * Every file is generated from `src/lib/agent/openuiViews.ts` and
 * `src/lib/agent/dashboardViews.ts`, the libraries the browser renders with,
 * so a guide cannot describe a component the renderer does not have. Node strips the TypeScript types on import.
 */

import { readFile, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  AGENT_UI_COMPONENTS_PATH,
  AGENT_UI_CORE_PATH,
  AGENT_UI_DASHBOARD_PATH,
  AGENT_UI_PROMPT_PATH,
  buildAgentUiPrompt,
  buildDashboardUiPrompt,
  buildViewCore,
  renderAgentUiComponentsFile,
  renderAgentUiCoreFile,
  renderAgentUiDashboardFile,
  renderAgentUiPromptFile,
  VIEW_REGISTRY_PATH,
} from '../src/lib/agent/openuiLibrary.ts'
import { forbiddenGuideLines } from '../src/lib/agent/openuiViews.ts'

// @openuidev/lang-core 1.x reports prompt generation and parses to its
// PostHog host from Node when OPENUI_RUNTIME_TELEMETRY_ENABLED is set; this
// flag turns that off whatever the environment says.
process.env.OPENUI_TELEMETRY_DISABLED = '1'

const scriptDir = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(scriptDir, '..', '..')
const registry = JSON.parse(await readFile(join(repoRoot, VIEW_REGISTRY_PATH), 'utf8'))

const written = [
  [AGENT_UI_PROMPT_PATH, buildAgentUiPrompt(registry), renderAgentUiPromptFile(registry)],
  [AGENT_UI_DASHBOARD_PATH, buildDashboardUiPrompt(registry), renderAgentUiDashboardFile(registry)],
  [AGENT_UI_CORE_PATH, buildViewCore(), renderAgentUiCoreFile()],
]
for (const [path, guide] of written) {
  const problems = forbiddenGuideLines(guide)
  if (problems.length > 0) {
    console.error(`${path} still holds text a view must not be taught:\n${problems.join('\n')}`)
    process.exit(1)
  }
}

for (const [path, guide, file] of written) {
  await writeFile(join(repoRoot, path), file, 'utf8')
  console.log(`Wrote ${path} (${guide.length} chars)`)
}
await writeFile(join(repoRoot, AGENT_UI_COMPONENTS_PATH), renderAgentUiComponentsFile(), 'utf8')
console.log(`Wrote ${AGENT_UI_COMPONENTS_PATH}`)

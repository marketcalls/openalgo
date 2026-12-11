/**
 * The view library and the files generated from it.
 *
 * The guide the model reads (`docs/prompt/openui-lang.md`) and the names
 * `render_ui` checks against (`docs/prompt/openui-components.json`) are
 * committed, because a production server has no Node.js. Regenerating and
 * comparing is what turns an OpenUI upgrade that changes a signature, or a
 * change to the view reads, into a failed build instead of a model taught a
 * library it is not given.
 */

import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { library as intelligentLibrary } from '@openuidev/intelligent-ui-library'
import { generateSystemPrompt } from '@openuidev/react-lang'
import { describe, expect, it } from 'vitest'
import { agentViewLibrary } from '@/components/agent/viz/viewComponents'
import {
  AGENT_UI_COMPONENTS_PATH,
  AGENT_UI_PROMPT_PATH,
  buildAgentUiPrompt,
  foldToAscii,
  generationLibrary,
  renderAgentUiComponentsFile,
  renderAgentUiPromptFile,
} from './openuiLibrary'
import {
  FORBIDDEN_GUIDE_TEXT,
  forbiddenGuideLines,
  MARKET_COMPONENTS,
  REMOVED_COMPONENTS,
  type ViewRegistry,
  SPARKLINE,
  WEB_SOURCES,
} from './openuiViews'
import registryJson from './viewTools.generated.json'

const registry = registryJson as ViewRegistry

function repoFile(path: string): string {
  for (const prefix of ['.', '..', '../..']) {
    const candidate = resolve(process.cwd(), prefix, path)
    if (existsSync(candidate)) return readFileSync(candidate, 'utf8').replace(/\r\n/g, '\n')
  }
  throw new Error(
    `${path} was not found. Generate it: cd frontend && node scripts/generate-openui-prompt.mjs`
  )
}

describe('the committed files', () => {
  it('are what the library and the view reads generate now', () => {
    expect(repoFile(AGENT_UI_PROMPT_PATH)).toBe(renderAgentUiPromptFile(registry))
    expect(repoFile(AGENT_UI_COMPONENTS_PATH)).toBe(renderAgentUiComponentsFile())
  })
})

describe('the library', () => {
  it('is the same in the browser as the one the guide is generated from', () => {
    expect(agentViewLibrary.toSpec()).toEqual(generationLibrary().toSpec())
  })

  it('is the Intelligent UI library without the components that load a URL or raw HTML', () => {
    const names = Object.keys(agentViewLibrary.components)
    expect(REMOVED_COMPONENTS).toEqual(['HtmlView', 'Image', 'YouTube', 'Link'])
    for (const removed of REMOVED_COMPONENTS) expect(names).not.toContain(removed)
    const kept = Object.keys(intelligentLibrary.components).filter(
      (name) => !REMOVED_COMPONENTS.includes(name)
    )
    expect(names).toEqual([...kept, ...MARKET_COMPONENTS, SPARKLINE, WEB_SOURCES])
    expect(agentViewLibrary.root).toBe('Col')
    expect(Object.keys(agentViewLibrary.functions ?? {})).toEqual(
      Object.keys(intelligentLibrary.functions ?? {})
    )
  })

  it('renders each kept component with the renderer the library ships', () => {
    for (const [name, component] of Object.entries(intelligentLibrary.components)) {
      if (REMOVED_COMPONENTS.includes(name)) continue
      expect(agentViewLibrary.components[name].component).toBe(component.component)
    }
  })

  it('has one custom action, and it only fills the order form', () => {
    expect(Object.keys(agentViewLibrary.actions ?? {})).toEqual(['FillOrderTicket'])
  })
})

describe('the guide', () => {
  const guide = buildAgentUiPrompt(registry)

  it('names every component and every read, and never the literal undefined', () => {
    for (const name of Object.keys(agentViewLibrary.components)) expect(guide).toContain(name)
    for (const view of registry.views.filter((entry) => entry.served !== 'component')) {
      expect(guide).toContain(view.name)
    }
    expect(guide).not.toMatch(/\bundefined\(/)
  })

  it('teaches nothing a view refuses', () => {
    expect(forbiddenGuideLines(guide)).toEqual([])
    for (const line of guide.split('\n')) {
      if (!line.includes('WebSources(')) expect(line).not.toMatch(FORBIDDEN_GUIDE_TEXT)
    }
    expect(guide).not.toContain('## Mutation')
    expect(guide).not.toContain('### Default values')
  })

  it('says Query defaults are always empty and numbers are never typed', () => {
    expect(guide).toContain('Query defaults are always empty')
    expect(guide).toContain('Never type a price')
  })

  it('shows a line chart over a Query with a Select that reruns it', () => {
    expect(guide).toContain('range = Select($interval, [')
    expect(guide).toContain('interval: $interval}')
    expect(guide).toContain('chart = Chart($kind, h.candles, "timestamp", ["close"])')
  })

  it('carries the examples and rules the library ships, without the ones about images', () => {
    expect(guide).toContain('Pasta night for')
    expect(guide).toContain('Three days in Lisbon')
    expect(guide).toContain('Build a small bookcase')
    expect(guide).toContain('Compose the answer like a page')
    expect(guide).not.toContain('Use Image only')
    expect(guide).not.toContain('media row')
  })

  it('is plain ASCII', () => {
    expect(foldToAscii(guide)).toBe(guide)
    expect(guide).not.toMatch(/[^\t\n\r -~]/)
  })

  it('is generated with the library spec, the call that names components', () => {
    expect(generateSystemPrompt({ library: generationLibrary().toSpec() })).not.toMatch(
      /\bundefined\(/
    )
  })
})

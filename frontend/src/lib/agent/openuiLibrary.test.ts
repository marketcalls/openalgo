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
import { dashboardComponents } from '@openuidev/dashboard-library'
import { library as intelligentLibrary } from '@openuidev/intelligent-ui-library'
import { generateSystemPrompt, type Library } from '@openuidev/react-lang'
import { describe, expect, it } from 'vitest'
import { AgentChart } from '@/components/agent/viz/AgentChart'
import { dashboardViewLibrary } from '@/components/agent/viz/dashboardView'
import { agentViewLibrary } from '@/components/agent/viz/viewComponents'
import { componentParameters, type ParameterHolds } from './componentParameters'
import {
  AGENT_UI_COMPONENTS_PATH,
  AGENT_UI_CORE_PATH,
  AGENT_UI_DASHBOARD_PATH,
  AGENT_UI_PROMPT_PATH,
  buildAgentUiPrompt,
  buildDashboardUiPrompt,
  buildViewCore,
  foldToAscii,
  generationDashboardLibrary,
  generationLibrary,
  renderAgentUiComponentsFile,
  renderAgentUiCoreFile,
  renderAgentUiDashboardFile,
  renderAgentUiPromptFile,
} from './openuiLibrary'
import {
  CHART,
  FORBIDDEN_GUIDE_TEXT,
  forbiddenGuideLines,
  MARKET_COMPONENTS,
  REMOVED_COMPONENTS,
  SPARKLINE,
  type ViewRegistry,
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
    expect(repoFile(AGENT_UI_DASHBOARD_PATH)).toBe(renderAgentUiDashboardFile(registry))
    expect(repoFile(AGENT_UI_CORE_PATH)).toBe(renderAgentUiCoreFile())
  })
})

/** Every parameter of a library that holds this, as `Component.parameter`. */
function holding(holds: ParameterHolds, library: Library): string[] {
  return Object.entries(componentParameters(library)).flatMap(([component, parameters]) =>
    parameters
      .filter((parameter) => parameter.holds === holds)
      .map(({ name }) => `${component}.${name}`)
  )
}

describe('what a number written into a parameter is', () => {
  it('is a size, so no figure, in these dashboard parameters alone', () => {
    expect(holding('size', dashboardViewLibrary).sort()).toEqual([
      'GeoMap.limit',
      'Leaderboard.limit',
      'Row.height',
      'SmallMultiples.columns',
      'Table.pageSize',
    ])
  })

  it('is a size in these other parameters alone, the outlines of drawn shapes aside', () => {
    const outlines = /^\w+\.(opacity|strokeWidth)$/
    const sizes = holding('size', agentViewLibrary).filter((name) => !outlines.test(name))
    expect(sizes.sort()).toEqual([
      'Box.flex',
      'Box.gap',
      'Box.height',
      'Box.padding',
      'Box.radius',
      'Box.width',
      'Card.gap',
      'Card.padding',
      'Carousel.gap',
      'Carousel.itemWidth',
      'Chart.height',
      'Circle.cx',
      'Circle.cy',
      'Circle.r',
      'Col.gap',
      'Ellipse.cx',
      'Ellipse.cy',
      'Ellipse.rx',
      'Ellipse.ry',
      'Grid.columns',
      'Grid.gap',
      'Grid.minChildWidth',
      'Line.x1',
      'Line.x2',
      'Line.y1',
      'Line.y2',
      'Path.d',
      'Pressable.padding',
      'Pressable.radius',
      'Rect.rx',
      'Rect.width',
      'Rect.x',
      'Rect.y',
      'Row.gap',
      'Slider.max',
      'Slider.min',
      'Slider.step',
      'Svg.height',
      'Svg.viewBox',
      'Svg.width',
      'SvgText.size',
      'SvgText.x',
      'SvgText.y',
      'Text.maxLines',
      'TextArea.rows',
      'Timer.seconds',
    ])
  })

  it('counts from three digits on in these parameters alone', () => {
    expect(holding('level', dashboardViewLibrary)).toEqual(['Heatmap.midpoint'])
    expect(holding('level', agentViewLibrary).sort()).toEqual([
      'Input.value',
      'Rect.height',
      'Slider.value',
    ])
  })

  it('is a figure wherever a dashboard part draws a value', () => {
    expect(holding('figure', dashboardViewLibrary)).toEqual(
      expect.arrayContaining([
        'Column.values',
        'Goal.target',
        'KeyValue.value',
        'Kpi.previous',
        'Kpi.value',
        'Leaderboard.values',
        'Reference.value',
        'Series.values',
        'Stat.value',
        'Waterfall.values',
      ])
    )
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

  it('renders each kept component with the renderer the library ships, Table through Indian grouping and Chart with series labels', () => {
    for (const [name, component] of Object.entries(intelligentLibrary.components)) {
      if (REMOVED_COMPONENTS.includes(name)) continue
      if (name === 'Table') {
        expect(agentViewLibrary.components[name].component).not.toBe(component.component)
        expect(agentViewLibrary.components[name].props).toBe(component.props)
        continue
      }
      if (name === CHART) {
        expect(agentViewLibrary.components[name].component).toBe(AgentChart)
        continue
      }
      expect(agentViewLibrary.components[name].component).toBe(component.component)
    }
  })

  it("keeps the library Chart's arguments in their places and adds labels last", () => {
    const base = Object.keys(intelligentLibrary.components[CHART].props.shape)
    expect(Object.keys(agentViewLibrary.components[CHART].props.shape)).toEqual([...base, 'labels'])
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
  })

  it("gives each read a default of its result's shape, empty lists and no figures, and never types a number", () => {
    const section = guide.split('### Default values for Query results')[1]?.split('\n#')[0] ?? ''
    const listed = section.split('\n').filter((line) => line.startsWith('- '))
    expect(listed).toContain('- positions: {positions: []}')
    expect(listed).toContain('- history: {candles: []}')
    expect(listed).toContain('- funds: {}')
    for (const line of listed)
      expect(line.split(': ').slice(1).join(': ')).not.toMatch(/:\s*(-?\d|"|')/)
    expect(guide).not.toContain('Query defaults are always empty')
    expect(guide).toContain('Never type a price')
  })

  it('charts web figures as a cited donut and a read with Query, its numbers raw', () => {
    const donut = guide.match(/^chart = Chart\("donut".*$/m)?.[0] ?? ''
    expect(donut).not.toBe('')
    expect(guide.split(donut)[1]).toMatch(/^src = WebSources\(/m)
    expect(guide).toMatch(/^chart = Chart\("bar", g\.rows,/m)
    expect(guide).not.toMatch(/^\w+ = (Table|Chart)\(.*"\d+(\.\d+)?%"/m)
    expect(guide).toContain('Numbers typed by the assistant')
    expect(guide).toContain('bound with Query, never copied')
  })

  it('never lets a view type a market or account figure', () => {
    const rule = guide.match(/^.*Never type a price.*$/m)?.[0] ?? ''
    for (const figure of [
      'a candle',
      'change',
      '52-week high or low',
      'VWAP',
      'volume',
      'open interest',
      'a Greek',
      'P&L',
      'funds, holdings, positions',
    ]) {
      expect(rule).toContain(figure)
    }
  })

  it('draws a price over time with Candlestick, never Chart, and a trend against its reference', () => {
    expect(guide).toContain('chart = Candlestick("NIFTY", "NSE_INDEX", "D", $period, $kind)')
    expect(guide).toContain('never with Chart')
    expect(guide).not.toMatch(/Chart\([^)]*candles/)
    expect(guide).toContain('Sparkline(a.candles.close, a.reference_close)')
    expect(guide).toContain('call.matches[0].lotsize')
    expect(guide).not.toMatch(/@FillOrderTicket\([^)]*, 75\)/)
  })

  it("carries the library's rules, but not its examples, streaming advice or images", () => {
    expect(guide).toContain('Compose the answer like a page')
    for (const text of ['Pasta night for', 'Three days in Lisbon', 'Build a small bookcase']) {
      expect(guide).not.toContain(text)
    }
    expect(guide).not.toContain('Hoisting & Streaming')
    expect(guide).not.toContain('for optimal streaming')
    expect(guide).not.toContain('Use Image only')
    expect(guide).not.toContain('media row')
    expect(guide.match(/@FillOrderTicket\b/g)?.length).toBeGreaterThan(0)
    expect(guide).not.toMatch(/@FillOrderTicket, @Set, @Reset, @FillOrderTicket/)
  })

  it('names only the icons a view can draw', () => {
    expect(guide).toContain('Icon by name, one of: activity, arrow-down')
    expect(guide).not.toContain('Lucide icon by name')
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

describe('the dashboard library', () => {
  it('is the same in the browser as the one its guide is generated from', () => {
    expect(dashboardViewLibrary.toSpec()).toEqual(generationDashboardLibrary().toSpec())
  })

  it('is every dashboard component, drawn as the library ships it, with WebSources, rooted at Dashboard', () => {
    const names = Object.keys(dashboardViewLibrary.components)
    expect(dashboardComponents).toHaveLength(45)
    expect(names).toEqual([...dashboardComponents.map((component) => component.name), WEB_SOURCES])
    expect(dashboardViewLibrary.root).toBe('Dashboard')
    for (const component of dashboardComponents) {
      expect(dashboardViewLibrary.components[component.name].component).toBe(component.component)
    }
    expect(Object.keys(dashboardViewLibrary.actions ?? {})).toEqual([])
  })

  it("takes WebSources among the Dashboard's own children", () => {
    const schema = JSON.stringify(dashboardViewLibrary.toJSONSchema().$defs?.Dashboard)
    expect(schema).toContain('WebSources')
  })
})

describe('the dashboard guide', () => {
  const guide = buildDashboardUiPrompt(registry)

  it("names every component and every read, with the library's chooser notes", () => {
    for (const name of Object.keys(dashboardViewLibrary.components)) expect(guide).toContain(name)
    for (const view of registry.views.filter((entry) => entry.served !== 'component')) {
      expect(guide).toContain(view.name)
    }
    expect(guide).toContain('Pick the group by the question, then the chart')
    expect(guide).toContain('Many series of one measure -> SmallMultiples')
    expect(guide).toContain('- positions: {positions: []}')
  })

  it('teaches nothing a view refuses, and is plain ASCII', () => {
    expect(forbiddenGuideLines(guide)).toEqual([])
    expect(guide).not.toMatch(/[^\t\n\r -~]/)
    expect(guide).toContain('Never type a price')
    expect(guide).toContain('Numbers typed by the assistant')
  })
})

describe('the view core every prompt carries', () => {
  const core = buildViewCore()

  it('names both roots, the dashboard parts a first view needs, and the chooser rules, under its cap', () => {
    expect(core.length).toBeGreaterThan(2000)
    expect(core.length).toBeLessThanOrEqual(3500)
    for (const text of [
      'root = Dashboard(',
      'root = Col(',
      'Donut(labels, values',
      'Leaderboard(labels, values',
      'TimeSeries(labels, series',
      'SmallMultiples',
      'WebSources(pages)',
      'Numbers typed by the assistant',
      'topic dashboard',
      'topic openui',
    ]) {
      expect(core).toContain(text)
    }
    expect(forbiddenGuideLines(core)).toEqual([])
    expect(core).not.toMatch(/[^\t\n\r -~]/)
  })
})

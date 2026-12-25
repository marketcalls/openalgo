import { Blocks, CandlestickChart, Server, ShieldCheck, Sigma, Zap } from 'lucide-react'
import { tools } from '@/lib/tools'
import { cn } from '@/lib/utils'
import { GUTTER, HOME_COLUMN, HOME_SECTION_Y, ICON_BOX, RULE } from './publicStyles'
import { SectionHead } from './SectionHead'

// The surfaces that share one broker session and feed inside a single
// self-hosted instance. Counts come from the code: tools.length is the /tools
// registry, nodeTypes in components/flow/nodes is the Flow palette, and the
// indicator count is what openalgo-charts ships.
const platformDesks = [
  {
    icon: Server,
    title: 'Self-hosted algo trading',
    desc: 'A unified broker API and execution engine on your own server, driven from TradingView, Amibroker, ChartInk, Excel, Python or MCP.',
  },
  {
    icon: CandlestickChart,
    title: 'Charting platform',
    desc: 'Chart-based trading in the built-in terminal: fire and manage orders from the chart itself, with 102 indicators on real market data.',
  },
  {
    icon: Blocks,
    title: 'No-code strategy builder',
    desc: 'Flow is a drag-and-drop canvas: wire 63 node types from triggers to indicators, conditions and orders, then activate it to run on its own.',
  },
  {
    icon: Sigma,
    title: 'Options trading platform',
    desc: `${tools.length} built-in tools: option chain, Greeks, OI tracker, max pain, vol surface, GEX, IV smile, straddles and arbitrage, plus portfolio and SIP backtesters.`,
  },
  {
    icon: Zap,
    title: 'Scalping platform',
    desc: 'A keyboard-driven scalping terminal: arrow keys fire CE and PE orders, F6 flattens every position and F7 cancels every pending order.',
  },
  {
    icon: ShieldCheck,
    title: 'Sandbox testing',
    desc: 'Analyzer mode runs any strategy against real market data with 1 crore of sandbox capital and exchange-aligned auto square-off.',
  },
]

/** One platform, many desks: six cards under a centred head. */
export function HomeDesks() {
  return (
    <section className={cn(HOME_SECTION_Y, GUTTER)}>
      <SectionHead
        icon={Server}
        label="One platform, many desks"
        title={
          <>
            Not just an algo trading platform.
            <span className="block text-text-2">A complete trading desk.</span>
          </>
        }
        lede="Execution is only the starting point. Charting, no-code strategy building, options analytics, scalping and sandbox testing all run inside the same self-hosted stack."
      />
      <div className={cn(HOME_COLUMN, 'grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:gap-5')}>
        {platformDesks.map((desk) => (
          <div
            key={desk.title}
            className={cn('flex flex-col gap-3 border border-line bg-card p-5 md:p-6', RULE)}
          >
            <div className={ICON_BOX}>
              <desk.icon aria-hidden="true" className="size-4" />
            </div>
            <h3 className="text-base leading-6 font-semibold text-foreground md:text-lg md:leading-7">
              {desk.title}
            </h3>
            <p className="text-sm leading-5 text-text-2">{desk.desc}</p>
          </div>
        ))}
      </div>
    </section>
  )
}

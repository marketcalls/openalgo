import { Bot, type LucideIcon, Sparkles, Wand2 } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { GUTTER, HOME_COLUMN, HOME_SECTION_Y, MICRO, RULE } from './publicStyles'
import { SectionHead } from './SectionHead'

const AI_TILES: {
  icon: LucideIcon
  title: string
  kicker: string
  text: string
  tags: string[]
}[] = [
  {
    icon: Bot,
    title: 'OpenAlgo MCP',
    kicker: 'Trade by Chatting',
    text: 'Connect your OpenAlgo account to Claude, Cursor, Windsurf, or ChatGPT. Place orders, check positions, and pull live prices by simply asking - no dashboards, no clicks.',
    tags: ['25+ built-in actions', 'Claude / Cursor / Windsurf / ChatGPT', 'Runs on your computer'],
  },
  {
    icon: Wand2,
    title: 'OpenAlgo Skills',
    kicker: 'Chart, Scan & Backtest',
    text: 'Ready-made trading abilities you can drop into your AI assistant - charts, scanners, custom indicators, and backtests with real brokerage costs. Works with 40+ AI apps.',
    tags: ['100+ indicators', '12 ready-made strategies', 'India / US / Crypto'],
  },
]

/**
 * Made for AI: two cards under a centred head. They are not links, so they
 * carry no arrow.
 */
export function HomeAi() {
  return (
    <section className={cn(HOME_SECTION_Y, GUTTER)}>
      <SectionHead
        icon={Sparkles}
        label="Made for AI"
        title="Trade & Research With Your AI"
        lede="Two simple ways to bring AI into your trading - talk to your account like a trading desk, or give your AI a toolkit to chart, scan, and backtest for you."
      />
      <div className={cn(HOME_COLUMN, 'grid gap-4 md:grid-cols-2 xl:gap-5')}>
        {AI_TILES.map((tile) => (
          <div
            key={tile.title}
            className={cn('flex flex-col gap-4 border border-line bg-card p-5 md:p-6 xl:p-8', RULE)}
          >
            <div className="flex items-start gap-3 md:gap-4">
              <div className="flex size-10 shrink-0 items-center justify-center rounded-md border border-line bg-raised text-text-2">
                <tile.icon aria-hidden="true" className="size-5" />
              </div>
              <div className="flex min-w-0 flex-col gap-0.5">
                <h3 className="text-xl leading-7 font-semibold tracking-[-0.02em] text-foreground font-stretch-[112.5%] md:text-2xl md:leading-8">
                  {tile.title}
                </h3>
                <p className={MICRO}>{tile.kicker}</p>
              </div>
            </div>
            <p className="max-w-[40rem] text-sm leading-5 text-text-2 md:text-base md:leading-6">
              {tile.text}
            </p>
            <div className="flex flex-wrap gap-2">
              {tile.tags.map((tag) => (
                <Badge key={tag} variant="secondary" className="whitespace-normal">
                  {tag}
                </Badge>
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

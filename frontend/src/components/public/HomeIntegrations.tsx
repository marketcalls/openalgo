import { cn } from '@/lib/utils'
import { MICRO, RULE } from './publicStyles'

// The same groups and names as the Integrates with section on openalgo.in,
// so the two front pages agree. No broker is named here.
const INTEGRATIONS: { group: string; names: string[] }[] = [
  {
    group: 'Trading platforms',
    names: [
      'Amibroker',
      'TradingView',
      'GoCharting',
      'MetaTrader',
      'NinjaTrader',
      'ChartInk',
      'Excel',
      'Google Sheets',
    ],
  },
  {
    group: 'SDK',
    names: [
      'Python',
      'Node.js',
      'Java',
      '.NET',
      'Go',
      'Rust',
      'R',
      'MATLAB',
      'MQL5',
      'NinjaScript',
    ],
  },
  {
    group: 'Digital assistants',
    names: ['OpenClaw', 'Hermes Agent', 'GrokBot', 'N8N', 'OpenBot', 'OpenMausBot'],
  },
  { group: 'Agents', names: ['Claude Code', 'OpenCode', 'Codex', 'Antigravity', 'Grok Build'] },
  { group: 'Alerts', names: ['Telegram', 'WhatsApp', 'Slack', 'Discord'] },
]

// Its own gutters, because beside the hero it sits in a narrower column.
const INSET = 'px-4 md:px-6 xl:px-8'

/**
 * The Integrates With list: one row per group on hairlines, the group as a
 * micro label and its names as rounded chips, as openalgo.in draws them (the
 * owner asked for that look). None of them is a link.
 */
export function HomeIntegrations({ className }: { className?: string }) {
  return (
    <section className={cn('flex flex-col', className)}>
      <h2
        id="integrations-heading"
        className={cn(MICRO, INSET, 'flex h-10 shrink-0 items-center border-b border-line', RULE)}
      >
        Integrates With
      </h2>
      <dl aria-labelledby="integrations-heading" className="flex flex-1 flex-col">
        {INTEGRATIONS.map((row) => (
          <div
            key={row.group}
            className={cn(
              'grid flex-1 content-center gap-2 border-b border-line py-3 last:border-b-0 sm:grid-cols-[9rem_1fr] sm:gap-6 lg:grid-cols-1 lg:gap-2 xl:grid-cols-[8.5rem_1fr] xl:gap-6 xl:py-4',
              INSET,
              RULE
            )}
          >
            <dt className={cn(MICRO, 'text-text-2 sm:pt-0.5 lg:pt-0 xl:pt-0.5')}>{row.group}</dt>
            <dd>
              <ul className="flex flex-wrap gap-2">
                {row.names.map((name) => (
                  <li
                    key={name}
                    className={cn(
                      'rounded-full border border-line px-3 py-1 text-sm leading-5 text-text-2',
                      RULE
                    )}
                  >
                    {name}
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

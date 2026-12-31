import { cn } from '@/lib/utils'
import { GUTTER, HOME_SECTION_Y, MICRO, RULE } from './publicStyles'

// The same groups and names as the Integrates with section on openalgo.in,
// so the two front pages agree, but for one: a project OpenAlgo's code is
// ported from is named only in its files' attribution headers
// (test_attribution_names.py). No broker is named here.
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
    names: ['OpenClaw', 'Hermes Agent', 'GrokBot', 'N8N', 'OpenBot'],
  },
  { group: 'Agents', names: ['Claude Code', 'OpenCode', 'Codex', 'Antigravity', 'Grok Build'] },
  { group: 'Alerts', names: ['Telegram', 'WhatsApp', 'Slack', 'Discord'] },
]

/**
 * The Integrates With list, as openalgo.in draws it: one panel under a centred
 * micro heading, a row per group on hairlines, the group at the left and its
 * names as rounded chips at the right (the group above its names on phones).
 * None of them is a link.
 */
export function HomeIntegrations() {
  return (
    <section className={cn(HOME_SECTION_Y, GUTTER)}>
      <div className="mx-auto flex max-w-4xl flex-col items-center gap-6">
        <h2 id="integrations-heading" className={MICRO}>
          Integrates With
        </h2>
        <dl
          aria-labelledby="integrations-heading"
          className={cn('w-full border border-line bg-card', RULE)}
        >
          {INTEGRATIONS.map((row) => (
            <div
              key={row.group}
              className={cn(
                'grid gap-3 border-b border-line px-4 py-4 last:border-b-0 md:grid-cols-[12rem_1fr] md:gap-6 md:px-6 md:py-5',
                RULE
              )}
            >
              <dt className={cn(MICRO, 'text-foreground md:flex md:min-h-7.5 md:items-center md:self-start')}>
                {row.group}
              </dt>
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
      </div>
    </section>
  )
}

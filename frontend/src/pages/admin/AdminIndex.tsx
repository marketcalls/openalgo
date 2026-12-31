import {
  Activity,
  ArrowRight,
  Bot,
  Calendar,
  Clock,
  Gauge,
  Globe,
  MonitorSmartphone,
  Shield,
  Snowflake,
  Zap,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { adminApi } from '@/api/admin'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import type { AdminStats } from '@/types/admin'
import { AdminBand, AdminPage, AdminPanel, RULE } from './AdminParts'

export default function AdminIndex() {
  const [stats, setStats] = useState<AdminStats | null>(null)
  const [isLoading, setIsLoading] = useState(true)

  useEffect(() => {
    const fetchStats = async () => {
      try {
        const data = await adminApi.getStats()
        setStats(data)
      } catch (_error) {
      } finally {
        setIsLoading(false)
      }
    }

    fetchStats()
  }, [])

  const adminCards = [
    {
      title: 'Freeze Quantity',
      description: 'Manage F&O freeze quantity limits for order splitting',
      icon: Snowflake,
      href: '/admin/freeze',
      count: stats?.freeze_count,
      countLabel: 'entries',
    },
    {
      title: 'Market Holidays',
      description: 'View and manage market holidays for all exchanges',
      icon: Calendar,
      href: '/admin/holidays',
      count: stats?.holiday_count,
      countLabel: 'holidays',
    },
    {
      title: 'Market Timings',
      description: 'Configure trading session timings for each exchange',
      icon: Clock,
      href: '/admin/timings',
      count: 7,
      countLabel: 'exchanges',
    },
    {
      title: 'Security Dashboard',
      description: 'Monitor IP bans, API abuse, and security threats',
      icon: Shield,
      href: '/logs/security',
      countLabel: 'monitoring',
    },
    {
      title: 'Traffic Dashboard',
      description: 'Monitor HTTP traffic and API request logs',
      icon: Activity,
      href: '/logs/traffic',
      countLabel: 'monitoring',
    },
    {
      title: 'Latency Dashboard',
      description: 'Monitor order execution and API latency',
      icon: Zap,
      href: '/logs/latency',
      countLabel: 'monitoring',
    },
    {
      title: 'Diagnostics',
      description: 'System info, errors, latency probes, and downloadable report for support',
      icon: Gauge,
      href: '/admin/diagnostics',
      countLabel: 'troubleshoot',
    },
    {
      title: 'Agent Config',
      description: 'LLM providers and models, API keys, trading switch, and web search',
      icon: Bot,
      href: '/agent/config',
      countLabel: 'models and keys',
    },
    {
      title: 'Remote MCP',
      description: 'Approve OAuth clients, browse tool-call audit log, kill switch',
      icon: Globe,
      href: '/admin/remote-mcp',
      countLabel: 'AI clients',
    },
    {
      title: 'Device sign-in',
      description: 'Turn sign-in with a code on or off for the mobile and TV apps, and trading',
      icon: MonitorSmartphone,
      href: '/admin/device-sign-in',
      countLabel: 'mobile and TV',
    },
  ]

  return (
    <AdminPage
      title="Admin Dashboard"
      aria-busy={isLoading || undefined}
      // The first load blocks the page, so nothing is acted on before the data arrives.
      inert={isLoading || undefined}
    >
      <AdminBand description="Manage system settings, market data, and configurations" />

      {/* Tiles on hairlines: the grid runs one pixel past the edge so the last column's rule is clipped. */}
      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5">
          {adminCards.map((card) => {
            // The first two counts come from the stats call; until it answers they are placeholders.
            const counting = isLoading && 'count' in card && card.count === undefined
            return (
              // Phones: a list row (icon, then title, count and arrow on one line). From 768:
              // a tile (icon and count, then title and arrow, the description, the footer).
              <Link
                key={card.href}
                to={card.href}
                className={cn(
                  'group bg-surface grid grid-cols-[1.75rem_minmax(0,1fr)_auto_auto] content-start gap-x-3 border-r border-b border-line p-3 transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none md:grid-cols-[minmax(0,1fr)_auto] md:grid-rows-[auto_auto_auto_1fr] md:gap-x-2 lg:min-h-43 xl:p-4',
                  RULE
                )}
              >
                <span className="bg-raised group-hover:bg-pressed col-start-1 row-span-3 row-start-1 flex size-7 items-center justify-center self-start rounded-md md:row-span-1 md:row-start-1">
                  <card.icon aria-hidden="true" className="text-text-2 size-4" />
                </span>
                {counting ? (
                  <Skeleton className="col-start-3 row-start-1 h-5 w-16 self-center md:col-span-2 md:col-start-1 md:justify-self-end" />
                ) : card.count !== undefined ? (
                  <Badge
                    variant="secondary"
                    className="col-start-3 row-start-1 self-center font-mono md:col-span-2 md:col-start-1 md:justify-self-end"
                  >
                    {card.count} {card.countLabel}
                  </Badge>
                ) : null}
                <span className="text-foreground col-start-2 row-start-1 self-center text-sm leading-5 font-semibold md:col-start-1 md:row-start-2 md:mt-3">
                  {card.title}
                </span>
                <ArrowRight
                  aria-hidden="true"
                  className="text-text-3 group-hover:text-foreground col-start-4 row-start-1 size-4 self-center md:col-start-2 md:row-start-2 md:mt-3 md:justify-self-end"
                />
                <span className="text-text-2 col-span-3 col-start-2 row-start-2 pt-1 text-xs leading-4 md:col-span-2 md:col-start-1 md:row-start-3">
                  {card.description}
                </span>
                <span className="text-text-3 col-span-3 col-start-2 row-start-3 pt-1 text-xs leading-4 md:col-span-2 md:col-start-1 md:row-start-4 md:self-end md:pt-4">
                  Click to manage {card.title.toLowerCase()}
                </span>
              </Link>
            )
          })}
        </div>
      </div>

      <AdminPanel title="About Admin Settings" className={cn('border-b border-line', RULE)}>
        <div className="text-text-2 space-y-2 px-(--card-pad) py-3 text-sm leading-5">
          <p>The admin dashboard provides tools to manage critical system configurations:</p>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              <strong className="text-foreground font-semibold">Freeze Quantity:</strong> Set
              maximum order quantities for F&O instruments. Orders exceeding these limits will be
              automatically split.
            </li>
            <li>
              <strong className="text-foreground font-semibold">Market Holidays:</strong> Maintain
              the holiday calendar for all supported exchanges (NSE, BSE, NFO, BFO, MCX, CDS, BCD).
            </li>
            <li>
              <strong className="text-foreground font-semibold">Market Timings:</strong> Configure
              trading session timings for each exchange, including special sessions like Muhurat
              trading.
            </li>
          </ul>
        </div>
      </AdminPanel>
    </AdminPage>
  )
}

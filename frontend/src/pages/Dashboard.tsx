import {
  ArrowRight,
  BarChart3,
  BookOpen,
  ChevronRight,
  CircleAlert,
  ExternalLink,
  FileText,
  GraduationCap,
  Search,
  Zap,
} from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useInsertionEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { BookBand, StatCell, StatStrip } from '@/components/books-a/BookParts'
import { MISSING, RULE } from '@/components/books-a/bookStyles'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { LG_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { onModeChange } from '@/stores/themeStore'

interface MarginData {
  availablecash: string
  collateral: string
  m2munrealized: string
  m2mrealized: string
  utiliseddebits: string
}

interface MasterContractStatus {
  status: 'pending' | 'downloading' | 'success' | 'error'
  message?: string
  total_symbols?: number
}

// Format number in Indian format with Cr/L suffixes
function formatIndianNumber(value: string | number): string {
  const num = typeof value === 'string' ? parseFloat(value) : value
  if (Number.isNaN(num)) return '0.00'

  const isNegative = num < 0
  const absNum = Math.abs(num)

  let formatted: string
  if (absNum >= 10000000) {
    // 1 Crore or more
    formatted = `${(absNum / 10000000).toFixed(2)}Cr`
  } else if (absNum >= 100000) {
    // 1 Lakh or more
    formatted = `${(absNum / 100000).toFixed(2)}L`
  } else {
    // Less than 1 Lakh - just decimal format
    formatted = absNum.toFixed(2)
  }

  return isNegative ? `-${formatted}` : formatted
}

// The tone of a P&L figure: profit above zero, loss below, ink at zero.
function getPnLColor(value: string | number): string {
  const num = typeof value === 'string' ? parseFloat(value) : value
  if (num > 0) return 'text-profit'
  if (num < 0) return 'text-loss'
  return 'text-foreground'
}

// From 1024 the funds sit in one row.
const WIDE = LG_UP_QUERY

/** A Quick Access tile: a grid cell from 768 up, a 56-high row on a phone. */
function QuickAccessTile({
  card,
}: {
  card: {
    href: string
    label: string
    description: string
    icon: typeof Search
    external?: boolean
  }
}) {
  const className = cn(
    'group relative flex min-h-14 items-center gap-3 border-b border-line px-3 py-2 transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none',
    'md:min-h-34 md:flex-col md:items-start md:justify-start md:border-r md:p-3 xl:p-4',
    // The tile grid's lines dash in Analyzer from 768; on a phone the tiles
    // are list rows, whose lines stay solid.
    'md:[--tw-border-style:var(--rule-style)]'
  )
  const content = (
    <>
      <span className="bg-raised flex size-10 shrink-0 items-center justify-center rounded-md border border-line md:size-9">
        <card.icon aria-hidden="true" className="text-text-2 size-5 md:size-4" />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5 md:mt-1">
        <h3 className="text-foreground text-sm leading-5 font-medium md:font-semibold">
          {card.label}
        </h3>
        <p className="text-text-2 text-xs leading-4 md:text-sm md:leading-5">{card.description}</p>
      </div>
      {card.external ? (
        <ExternalLink
          aria-hidden="true"
          className="text-text-3 size-4 shrink-0 md:absolute md:top-3 md:right-3 xl:top-4 xl:right-4"
        />
      ) : (
        <>
          <ChevronRight aria-hidden="true" className="text-text-3 size-4 shrink-0 md:hidden" />
          <ArrowRight
            aria-hidden="true"
            className="text-text-3 absolute top-3 right-3 hidden size-4 md:block xl:top-4 xl:right-4"
          />
        </>
      )}
    </>
  )

  if (card.external) {
    return (
      <a href={card.href} target="_blank" rel="noopener noreferrer" className={className}>
        {content}
      </a>
    )
  }
  return (
    <Link to={card.href} className={className}>
      {content}
    </Link>
  )
}

/** The expired states replace the page: a centred title, one sentence and the way back. */
function ExpiredNotice({
  title,
  message,
  action,
}: {
  title: string
  message: string
  action: ReactNode
}) {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 px-3 text-center">
      <h1 className="text-foreground text-lg leading-7 font-semibold md:text-xl">{title}</h1>
      <p className="text-text-2 max-w-md text-sm leading-5">{message}</p>
      <div className="mt-1 flex w-full justify-center max-md:[&>*]:w-full">{action}</div>
    </div>
  )
}

export default function Dashboard() {
  const [marginData, setMarginData] = useState<MarginData | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [masterContract, setMasterContract] = useState<MasterContractStatus>({
    status: 'pending',
  })
  const [isAuthenticated, setIsAuthenticated] = useState(true) // Assume authenticated initially
  // Broker token revoked/expired while the app session is still valid
  // (daily token rollover). Routes the user to /broker, not /login (#1400).
  const [brokerExpired, setBrokerExpired] = useState(false)
  const wide = useMediaQuery(WIDE)

  // Fetch dashboard funds data
  const fetchFundsData = useCallback(async () => {
    try {
      setIsLoading(true)
      const response = await fetch('/auth/dashboard-data', {
        credentials: 'include',
      })

      if (response.status === 401) {
        const body = await response.json().catch(() => null)
        if (body?.code === 'BROKER_SESSION_EXPIRED') {
          setBrokerExpired(true)
        } else {
          setIsAuthenticated(false)
        }
        setIsLoading(false)
        return
      }

      const data = await response.json()

      if (data.status === 'success' && data.data) {
        setMarginData(data.data)
        setError(null)
      } else {
        setError(data.message || 'Failed to fetch margin data')
      }
    } catch (_err) {
      setError('Failed to fetch margin data')
    } finally {
      setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchFundsData()
  }, [fetchFundsData])

  // Refresh funds when an order is placed (via SocketIO event)
  useOrderEventRefresh(fetchFundsData, {
    events: ['order_event', 'analyzer_update', 'close_position_event'],
  })

  // Listen for mode changes and refresh data
  useEffect(() => {
    const unsubscribe = onModeChange(() => {
      // Refresh funds data when mode changes
      fetchFundsData()
    })
    return () => unsubscribe()
  }, [fetchFundsData])

  // Check master contract status
  const checkMasterContractStatus = useCallback(async () => {
    try {
      const response = await fetch('/api/master-contract/status', {
        credentials: 'include',
        headers: { Accept: 'application/json' },
      })

      if (response.status === 401) {
        return
      }

      const data = await response.json()
      setMasterContract(data)
    } catch (_err) {
      setMasterContract({ status: 'error', message: 'Failed to check status' })
    }
  }, [])

  const masterContractRef = useRef(masterContract)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    masterContractRef.current = masterContract
  })
  useEffect(() => {
    checkMasterContractStatus()

    // Poll every 5 seconds until successful
    const interval = setInterval(() => {
      if (masterContractRef.current.status === 'success') return // Don't check again
      checkMasterContractStatus()
    }, 5000)

    return () => clearInterval(interval)
  }, [checkMasterContractStatus])

  // Master Contract LED: the dot carries the state's tone, the word stays in ink.
  const getMasterContractLedColor = () => {
    switch (masterContract.status) {
      case 'success':
        return 'bg-profit'
      case 'downloading':
        return 'bg-warning motion-safe:animate-pulse'
      case 'error':
        return 'bg-loss'
      default:
        return 'bg-text-3 motion-safe:animate-pulse'
    }
  }

  const getMasterContractStatusText = () => {
    switch (masterContract.status) {
      case 'success':
        return masterContract.total_symbols
          ? `Ready (${masterContract.total_symbols} symbols)`
          : 'Ready'
      case 'downloading':
        return 'Downloading...'
      case 'error':
        return 'Error'
      default:
        return 'Checking...'
    }
  }

  const quickAccessCards = [
    {
      href: '/search',
      label: 'OpenAlgo Symbols',
      description: 'Universal symbology across brokers',
      icon: Search,
    },
    {
      href: '/logs',
      label: 'Live Logs',
      description: 'Real-time trading activity logs',
      icon: FileText,
    },
    {
      href: 'https://docs.openalgo.in',
      label: 'Documentation',
      description: 'Tutorials, API docs & features',
      icon: BookOpen,
      external: true,
    },
    {
      href: '/pnl-tracker',
      label: 'P&L Tracker',
      description: 'Live intraday MTM tracker',
      icon: BarChart3,
    },
    {
      href: 'https://www.openalgo.in/learn',
      label: 'OpenVarsity',
      description: 'Learn algo trading with OpenAlgo',
      icon: GraduationCap,
      external: true,
    },
    {
      href: '/logs/latency',
      label: 'Latency Monitor',
      description: 'Monitor order & API latency',
      icon: Zap,
    },
  ]

  // Broker token expired but the app session is fine: send the user to the
  // broker reconnect flow, not /login (which would bounce back) — #1400.
  if (brokerExpired) {
    return (
      <ExpiredNotice
        title="Broker Session Expired"
        message="Your broker token has expired (brokers roll tokens daily). Reconnect to continue trading."
        action={
          <Button asChild className="max-md:h-11">
            <Link to="/broker">Reconnect Broker</Link>
          </Button>
        }
      />
    )
  }

  // If not authenticated, show login prompt
  if (!isAuthenticated) {
    return (
      <ExpiredNotice
        title="Session Expired"
        message="Please log in to access the dashboard."
        action={
          <Button asChild variant="link" className="w-auto max-md:h-11">
            <Link to="/login">Go to Login</Link>
          </Button>
        }
      />
    )
  }

  // A skeleton while the funds load, the missing dash for a figure that did not
  // arrive (formatIndianNumber would read it as 0.00), or the figure as sent.
  const fund = (value: string | undefined): ReactNode => {
    if (isLoading) return <Skeleton aria-hidden="true" className="my-1.5 h-6 w-24" />
    if (!marginData || value == null || value === '') return MISSING
    return formatIndianNumber(value)
  }

  const balance = (
    <StatCell
      key="balance"
      label="Available Balance"
      value={fund(marginData?.availablecash)}
      caption="Cash Balance"
      size="hero"
      className="col-span-2 lg:col-span-1"
    />
  )
  const collateral = (
    <StatCell
      key="collateral"
      label="Collateral"
      value={fund(marginData?.collateral)}
      caption="Total Collateral"
      size="pair-lead"
      className="md:col-span-3 lg:col-span-1"
    />
  )
  const unrealized = (
    <StatCell
      key="unrealized"
      label="Unrealized P&L"
      value={fund(marginData?.m2munrealized)}
      caption="Mark to Market"
      size="pair-lead"
      tone={marginData ? getPnLColor(marginData.m2munrealized) : undefined}
      className="md:col-span-2 lg:col-span-1"
    />
  )
  const realized = (
    <StatCell
      key="realized"
      label="Realized P&L"
      value={fund(marginData?.m2mrealized)}
      caption="Booked P&L"
      size="pair-lead"
      tone={marginData ? getPnLColor(marginData.m2mrealized) : undefined}
      className="md:col-span-2 lg:col-span-1"
    />
  )
  const utilised = (
    <StatCell
      key="utilised"
      label="Utilised Margin"
      value={fund(marginData?.utiliseddebits)}
      caption="Used Margin"
      size="pair-lead"
      className="md:col-span-3 lg:col-span-1"
    />
  )
  // From 1024 the five figures sit in one row, balance first. Below
  // that the money P&L reads first: Available Balance across the top, then
  // the P&L pair, then Collateral and Utilised Margin. The order is the
  // document's, not a CSS reorder, so a screen reader and the keyboard follow
  // what is drawn.
  const funds = wide
    ? [balance, collateral, unrealized, realized, utilised]
    : [balance, unrealized, realized, collateral, utilised]

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <BookBand
        title="Trading Dashboard"
        description="Overview of your trading account and market positions"
        actionsClassName="max-md:ml-0 max-md:shrink"
        actions={
          // Master Contract readiness: the gate for the whole session.
          <div className="bg-raised flex h-9 min-w-0 items-center gap-2 rounded-md border border-line px-3 text-sm leading-5 md:h-8">
            <span className="text-text-2 whitespace-nowrap">Master Contract:</span>
            <span
              aria-hidden="true"
              className={cn('size-2 shrink-0 rounded-full', getMasterContractLedColor())}
            />
            <span className="text-foreground truncate" title={masterContract.message}>
              {getMasterContractStatusText()}
            </span>
          </div>
        }
      />

      {/* Funds: one strip on hairlines. */}
      <StatStrip className="grid-cols-2 md:grid-cols-6 lg:grid-cols-5">{funds}</StatStrip>

      {/* Error Alert */}
      {error && (
        <div className={cn('bg-surface border-b border-line px-3 py-3 xl:px-4', RULE)}>
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        </div>
      )}

      {/* Quick Access Tools */}
      <section aria-labelledby="quick-access-heading" className="bg-surface">
        <h2
          id="quick-access-heading"
          className={cn(
            'text-foreground flex min-h-10 items-center border-b border-line px-3 text-sm leading-5 font-semibold max-md:min-h-11 max-md:text-base xl:px-4',
            RULE
          )}
        >
          Quick Access
        </h2>
        <div className="overflow-hidden">
          <div className="-mr-px grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3">
            {quickAccessCards.map((card) => (
              <QuickAccessTile key={card.href} card={card} />
            ))}
          </div>
        </div>
      </section>
    </div>
  )
}

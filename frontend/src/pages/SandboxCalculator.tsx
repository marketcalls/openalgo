import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { CircleAlert, Info, Loader2, Receipt } from 'lucide-react'
import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  CHARGE_SETTINGS_KEY,
  type ChargeSegment,
  type ChargeSettings,
  chargesErrorMessage,
  type Estimate,
  sandboxChargesApi,
} from '@/api/sandbox-charges'
import { SandboxBand, SandboxPanelHead, SandboxSectionNav } from '@/components/sandbox/SandboxParts'
import {
  FIGURE,
  INSET,
  MICRO,
  RULE,
  SEGMENTED_LIST,
  SEGMENTED_TRIGGER,
} from '@/components/sandbox/sandboxLook'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { CHARGE_WORDS, describePlan, type Money, pnlColor } from '@/lib/sandboxCharges'
import { cn, makeFormatCurrency } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'

/** Inside a card, rows and headings run to the card's edges at the card's own inset. */
const CARD_INSET = 'px-3 md:px-4'

/**
 * The same inset as a margin, for anything that draws a band or a hairline: the
 * heading bands, the row hairlines and the Net P&L rule stop at the card's
 * padding, in line with one another, instead of running to the card's edges.
 */
const CARD_EDGE = 'mx-3 md:mx-4'

/** How long typing must pause before the trade is priced again. */
const SETTLE_MS = 300

/**
 * The tabs of the Indian calculator, and the rate-card groups each one shows.
 *
 * There is no crypto tab. The server sends the segments of the logged-in
 * broker's market alone: an Indian broker gets these tabs, a crypto venue gets
 * its own calculator with no tabs at all, and the two are never on one page.
 * They are priced differently (a schedule of statutory charges here, a venue
 * fee and nothing else there), and a calculator that offered both would offer
 * a trader a market the account cannot trade.
 */
const INDIAN_TABS: { key: string; label: string; groups: string[] }[] = [
  { key: 'equity', label: 'Equities and F&O', groups: ['Equity', 'Equity F&O'] },
  { key: 'currency', label: 'Currency', groups: ['Currency'] },
  { key: 'commodity', label: 'Commodities', groups: ['Commodity'] },
]

const INDIAN_NOTE =
  'Quantity is in units, as on an order: one lot of 65 is 65. For options, the prices are the premium. A buy and a sell are priced together, as one contract note: STT and stamp duty to the nearest rupee, the other lines to the paisa. Each order is charged on its own when it fills, so the two fills can come to a paisa more or less than the figure here.'

const CRYPTO_NOTE =
  'A crypto trade is charged only the venue fee you enter on the Venue Fee page, with nothing added to it. Until you enter one, trades cost nothing here.'

/** A trade each card opens on, so the page shows figures before anything is typed. */
const EXAMPLES: Record<string, { buy: string; sell: string; quantity: string }> = {
  equity_intraday: { buy: '1000', sell: '1100', quantity: '400' },
  equity_delivery: { buy: '1000', sell: '1100', quantity: '400' },
  fno_futures: { buy: '1000', sell: '1100', quantity: '400' },
  fno_options: { buy: '100', sell: '110', quantity: '400' },
  currency_futures: { buy: '88.33', sell: '88.3525', quantity: '1000' },
  currency_options: { buy: '0.25', sell: '0.3', quantity: '1000' },
  commodity_futures: { buy: '250', sell: '252', quantity: '1000' },
  commodity_options: { buy: '100', sell: '110', quantity: '2500' },
  crypto_futures: { buy: '60000', sell: '60500', quantity: '1' },
  crypto_options: { buy: '500', sell: '550', quantity: '1' },
}
const FALLBACK_EXAMPLE = { buy: '100', sell: '110', quantity: '100' }

function useSettled<T>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delayMs)
    return () => window.clearTimeout(timer)
  }, [value, delayMs])
  return settled
}

function isPositive(value: string): boolean {
  const number = Number(value)
  return value.trim() !== '' && Number.isFinite(number) && number > 0
}

export default function SandboxCalculator() {
  const { user } = useAuthStore()
  const money = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])
  const settings = useQuery({ queryKey: CHARGE_SETTINGS_KEY, queryFn: sandboxChargesApi.settings })
  const [tab, setTab] = useState(INDIAN_TABS[0].key)
  // Below 768 the plan link leaves the band: the section nav's Charges covers it.
  const phone = useMediaQuery(PHONE_QUERY)

  if (settings.isLoading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div className="text-text-2 flex items-center justify-center gap-2 py-24 text-sm">
          <Loader2 className="size-4 animate-spin" />
          Loading the calculator
        </div>
      </div>
    )
  }

  if (settings.isError || !settings.data) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <SandboxSectionNav />
        <div className={cn('py-3', INSET)}>
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>
              {chargesErrorMessage(settings.error, 'The calculator could not be loaded.')}
            </AlertDescription>
          </Alert>
        </div>
      </div>
    )
  }

  const plan: ChargeSettings = settings.data
  const crypto = plan.market === 'crypto'
  const words = CHARGE_WORDS[plan.market]

  const description = (
    <p className="text-text-2 order-1 min-w-0 basis-full text-sm leading-5 md:order-3 xl:order-2 xl:flex-1 xl:basis-0">
      {crypto
        ? 'What a buy and a sell cost under the venue fee you have entered, before you place them'
        : 'What a buy and a sell cost under your brokerage plan, before you place them'}
    </p>
  )

  // The page's one primary: after a surprising figure, the next step is to change the plan.
  const planLink = !phone && (
    <Button asChild className="order-2 ml-auto md:h-9 xl:order-3 xl:h-8 xl:px-[11px]">
      <Link to="/sandbox/commissions">
        <Receipt />
        {words.plan}
      </Link>
    </Button>
  )

  const offAlert = !plan.enabled && (
    <div className={cn('border-b py-3', RULE, INSET)}>
      <Alert variant="info">
        <Info />
        <AlertDescription>
          Charges are switched off, so sandbox trades are not charged right now. These figures are
          what the same trades cost with charges on, and what they cost in a live account.
        </AlertDescription>
      </Alert>
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <h1 className="sr-only">{words.calculator}</h1>
      <SandboxSectionNav />
      {crypto ? (
        <>
          <SandboxBand>
            {description}
            {planLink}
          </SandboxBand>
          {offAlert}
          <SegmentCards segments={plan.segments} crypto money={money} note={CRYPTO_NOTE} />
        </>
      ) : (
        <Tabs value={tab} onValueChange={setTab} className="gap-0">
          <SandboxBand>
            <TabsList className={cn(SEGMENTED_LIST, 'order-2 md:order-1 md:h-8')}>
              {INDIAN_TABS.map((entry) => (
                <TabsTrigger key={entry.key} value={entry.key} className={SEGMENTED_TRIGGER}>
                  {entry.label}
                </TabsTrigger>
              ))}
            </TabsList>
            {description}
            {planLink}
          </SandboxBand>
          {offAlert}

          {INDIAN_TABS.map((entry) => (
            <TabsContent key={entry.key} value={entry.key}>
              <SegmentCards
                segments={plan.segments.filter((segment) => entry.groups.includes(segment.group))}
                crypto={false}
                money={money}
                note={INDIAN_NOTE}
              />
            </TabsContent>
          ))}
        </Tabs>
      )}
    </div>
  )
}

function SegmentCards({
  segments,
  crypto,
  money,
  note,
}: {
  segments: ChargeSegment[]
  crypto: boolean
  money: Money
  note: string
}) {
  return (
    <>
      {/* Cards meet on 1px hairlines; the last column's right rule and the last row's bottom rule are clipped. */}
      <div className={cn('overflow-hidden border-b', RULE)}>
        <div
          className={cn(
            '-mr-px -mb-px grid grid-cols-1 md:grid-cols-2',
            segments.length > 2 && 'xl:grid-cols-4'
          )}
        >
          {segments.map((segment) => (
            <SegmentCard key={segment.key} segment={segment} crypto={crypto} money={money} />
          ))}
        </div>
      </div>
      <p className={cn('text-text-2 max-w-[60rem] py-4 text-sm leading-5', INSET)}>{note}</p>
    </>
  )
}

interface SegmentCardProps {
  segment: ChargeSegment
  /** Crypto shows the venue fee alone, with none of the statutory lines. */
  crypto: boolean
  money: Money
}

function SegmentCard({ segment, crypto, money }: SegmentCardProps) {
  const example = EXAMPLES[segment.key] ?? FALLBACK_EXAMPLE
  // In the server's order, main exchange first, and the card opens on it: NSE
  // before BSE, NFO before BFO. Reading the codes off the rates object instead
  // gave them sorted, and every card opened on BSE.
  const exchanges = segment.exchanges
  const [exchange, setExchange] = useState(exchanges[0])
  const [buy, setBuy] = useState(example.buy)
  const [sell, setSell] = useState(example.sell)
  const [quantity, setQuantity] = useState(example.quantity)

  const typed = useMemo(() => ({ exchange, buy, sell, quantity }), [exchange, buy, sell, quantity])
  const trade = useSettled(typed, SETTLE_MS)
  const complete = isPositive(trade.buy) && isPositive(trade.sell) && isPositive(trade.quantity)

  // Priced by the server, under the saved plan. The plan is part of the key so
  // a card opened after the plan changed is priced again.
  const estimate = useQuery({
    queryKey: [
      'sandbox-charges',
      'estimate',
      segment.key,
      segment.flat,
      segment.percent,
      trade.exchange,
      trade.buy,
      trade.sell,
      trade.quantity,
    ],
    queryFn: () =>
      sandboxChargesApi.estimate({
        segment: segment.key,
        exchange: trade.exchange,
        buy_price: trade.buy,
        sell_price: trade.sell,
        quantity: trade.quantity,
      }),
    enabled: complete,
    placeholderData: keepPreviousData,
  })

  const result: Estimate | undefined = complete ? estimate.data : undefined
  const id = `calc-${segment.key}`

  return (
    <div data-testid={id} className={cn('flex min-w-0 flex-col border-r border-b', RULE)}>
      <SandboxPanelHead title={segment.label} className={CARD_INSET} />
      <div className={cn('flex flex-col gap-3 pt-3 pb-3 md:pt-4', CARD_INSET)}>
        <p className="text-text-2 text-xs leading-4">{segment.applies_to}</p>
        <div className="grid grid-cols-3 gap-2">
          <Field id={`${id}-buy`} label="Buy" value={buy} onChange={setBuy} />
          <Field id={`${id}-sell`} label="Sell" value={sell} onChange={setSell} />
          <Field id={`${id}-quantity`} label="Quantity" value={quantity} onChange={setQuantity} />
        </div>

        {/* A choice, so it reads as a segmented control; the only buttons in the card. */}
        {exchanges.length > 1 && (
          <fieldset>
            <legend className="sr-only">Exchange</legend>
            {/* A fieldset does not lay its children out as flex in every browser, so a div does. */}
            <div className="bg-raised flex h-11 w-full gap-0.5 rounded-md p-0.5 md:h-7 md:w-fit">
              {exchanges.map((code) => (
                <button
                  key={code}
                  type="button"
                  aria-pressed={code === exchange}
                  onClick={() => setExchange(code)}
                  className={cn(
                    'focus-visible:outline-ring flex-1 rounded-sm border px-2 font-mono text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 md:flex-none',
                    code === exchange
                      ? 'border-line bg-surface text-foreground'
                      : 'text-text-2 hover:text-foreground border-transparent'
                  )}
                >
                  {code}
                </button>
              ))}
            </div>
          </fieldset>
        )}
      </div>

      {estimate.isError && complete ? (
        <div className={cn('pb-4', CARD_INSET)}>
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>
              {chargesErrorMessage(estimate.error, 'These charges could not be worked out.')}
            </AlertDescription>
          </Alert>
        </div>
      ) : (
        <div className={cn('flex flex-1 flex-col text-sm', estimate.isFetching && 'opacity-70')}>
          <Row label="Turnover" value={result ? money(result.turnover) : null} />

          <Heading>{crypto ? 'Venue fee' : 'Brokerage'}</Heading>
          <Row
            label={crypto ? 'Fee' : 'Brokerage'}
            value={result ? money(result.total.brokerage) : null}
            testId={`${id}-brokerage`}
          />
          <p className={cn('text-text-2 pb-2 text-xs leading-4', CARD_INSET)}>
            {describePlan(
              segment.flat,
              segment.percent,
              money,
              CHARGE_WORDS[crypto ? 'crypto' : 'indian'].none
            )}
          </p>

          {!crypto && (
            <>
              <Heading>Statutory charges</Heading>
              <Row
                label={`${result?.stt_label || segment.statutory.stt_label || 'STT'} total`}
                value={result ? money(result.total.stt) : null}
                ruled
              />
              <Row
                label="Exchange txn charge"
                value={result ? money(result.total.exchange_charges) : null}
                ruled
              />
              <Row label="GST" value={result ? money(result.total.gst) : null} ruled />
              <Row
                label="SEBI charges"
                value={result ? money(result.total.sebi_charges) : null}
                ruled
              />
              <Row
                label="Stamp duty"
                value={result ? money(result.total.stamp_duty) : null}
                ruled
              />
            </>
          )}

          <Row
            label={crypto ? 'Total charges' : 'Total tax and charges'}
            value={result ? money(result.total.total_charges) : null}
            strong
            ruled
            testId={`${id}-total`}
          />
          <Row
            label="Points to breakeven"
            value={result ? String(result.points_to_breakeven) : null}
          />
          {/* The answer the card exists for, at its foot. */}
          <div
            className={cn(
              'mt-auto flex min-h-12 items-center justify-between gap-3 border-t py-2',
              RULE,
              CARD_EDGE
            )}
          >
            <span className="text-sm font-semibold">Net P&L</span>
            <span
              className={cn(
                FIGURE,
                'text-2xl leading-8 font-medium',
                result && pnlColor(result.net_pnl)
              )}
              data-testid={`${id}-net`}
            >
              {result ? money(result.net_pnl) : '--'}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}

function Field({
  id,
  label,
  value,
  onChange,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <Label htmlFor={id} className={MICRO}>
        {label}
      </Label>
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        min="0"
        step="any"
        aria-invalid={!isPositive(value)}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={cn(FIGURE, 'h-11 text-right md:h-9 xl:h-8')}
      />
    </div>
  )
}

/** A group's heading: a centred band inside the card's inset, as the boards draw it. */
function Heading({ children }: { children: ReactNode }) {
  return (
    <div
      className={cn(MICRO, 'bg-raised flex h-6 items-center justify-center rounded-sm', CARD_EDGE)}
    >
      {children}
    </div>
  )
}

function Row({
  label,
  value,
  strong,
  ruled,
  testId,
}: {
  label: string
  value: string | null
  strong?: boolean
  /** A hairline under the row. Rows before a heading, a plan line or the Net P&L foot go without. */
  ruled?: boolean
  testId?: string
}) {
  // Label and value stay adjacent siblings: the tests read a value as its label's next sibling.
  return (
    <div
      className={cn(
        'flex min-h-8 items-center justify-between gap-3 md:min-h-7',
        CARD_EDGE,
        strong && 'font-medium',
        ruled && 'border-grid border-b'
      )}
    >
      <span className={cn(strong ? 'text-foreground' : 'text-text-2')}>{label}</span>
      <span className={cn(FIGURE, 'text-right')} data-testid={testId}>
        {value ?? '--'}
      </span>
    </div>
  )
}

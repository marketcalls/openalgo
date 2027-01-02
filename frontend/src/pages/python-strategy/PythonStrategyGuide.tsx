import { Info } from 'lucide-react'
import { Link } from 'react-router'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useStrategyExchanges } from '@/hooks/useStrategyExchanges'
import { LG_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { GuideFaq } from './guide/GuideFaq'
import { CodeBlock, GuideSection, StepNumber } from './guide/GuideParts'
import { copyToClipboard, envVarsSnippet, sampleStrategy } from './guide/guideCode'
import { PyBand } from './parts/PyBand'
import { LINK, PRE, RULE, TABLE, TABLE_WRAP } from './parts/styles'

/** From 1024 the guide reads in two columns; below that, one column in source order. */
const TWO_COLUMNS = LG_UP_QUERY

/*
 * The two variable tables read as list rows below 1280, where the reference
 * column is narrow or the page is one column: the header labels stack, and
 * each name sits whole above its description. The table, row and cell
 * elements stay, so a screen reader still reads a table.
 */
const VARIABLE_ROWS = cn(
  'max-xl:[&_tr]:flex max-xl:[&_tr]:flex-col',
  'max-xl:[&_th]:h-auto max-xl:[&_th:first-child]:pt-2 max-xl:[&_th:last-child]:pb-2',
  'max-xl:[&_td:first-child]:pb-0.5 max-xl:[&_td:last-child]:pt-0'
)

/*
 * Worked Examples keeps its three columns from 768. On a phone each row is a
 * list row: the scenario on one line over a hairline, then each exchange over
 * what the strategy does.
 */
const SCENARIO_ROWS = cn(
  'max-md:[&_tr]:flex max-md:[&_tr]:flex-col',
  'max-md:[&_th]:h-auto max-md:[&_th:first-child]:pt-2 max-md:[&_th:last-child]:pb-2',
  'max-md:[&_td[rowspan]]:border-b max-md:[&_td[rowspan]]:border-grid max-md:[&_td[rowspan]_br]:hidden max-md:[&_td[rowspan]_span]:ml-2',
  'max-md:[&_td:nth-last-child(2)]:pb-0.5 max-md:[&_td:last-child]:pt-0'
)

export default function PythonStrategyGuide() {
  const { exchanges } = useStrategyExchanges()
  const twoColumns = useMediaQuery(TWO_COLUMNS)

  // The introduction
  const intro = (
    <div className={cn('border-b border-line p-3 xl:p-4', RULE)}>
      <p className="text-text-2 text-base leading-6">
        Self-host automated trading strategies inside OpenAlgo. Each strategy runs as an isolated
        subprocess with its own process, memory, and log file &mdash; managed through the{' '}
        <Link to="/python" className={LINK}>
          /python
        </Link>{' '}
        dashboard.
      </p>
    </div>
  )

  // Quick Start
  const quickStart = (
    <GuideSection
      title="Quick Start"
      meta="Get your first strategy running in 5 minutes"
      bodyClassName="space-y-4"
    >
      <div className="grid gap-4">
        <div className="flex gap-4">
          <StepNumber>1</StepNumber>
          <div>
            <p className="font-medium">Install OpenAlgo SDK</p>
            <div className="mt-1 flex items-center gap-2">
              <code className="bg-raised rounded-sm px-2 py-1 text-sm text-foreground">
                pip install openalgo
              </code>
              <Button
                variant="ghost"
                size="sm"
                className="max-md:h-11"
                onClick={() => copyToClipboard('pip install openalgo')}
              >
                Copy
              </Button>
            </div>
          </div>
        </div>
        <div className="flex gap-4">
          <StepNumber>2</StepNumber>
          <div>
            <p className="font-medium">Get your API Key</p>
            <p className="text-sm text-text-2">
              Go to{' '}
              <Link to="/apikey" className={LINK}>
                API Key
              </Link>{' '}
              page and copy your OpenAlgo API key
            </p>
          </div>
        </div>
        <div className="flex gap-4">
          <StepNumber>3</StepNumber>
          <div>
            <p className="font-medium">Write your strategy</p>
            <p className="text-sm text-text-2">
              Create a Python file (.py) with your trading logic. Read configuration from
              environment variables so it works both standalone and under the /python runner without
              edits. See the sample strategy below.
            </p>
          </div>
        </div>
        <div className="flex gap-4">
          <StepNumber>4</StepNumber>
          <div>
            <p className="font-medium">Upload and configure</p>
            <p className="text-sm text-text-2">
              On the{' '}
              <Link to="/python" className={LINK}>
                Python Strategies
              </Link>{' '}
              page, click <strong>Add Strategy</strong>. Pick a name, select the exchange (NSE / MCX
              / CRYPTO / etc.), and add any custom parameters as environment variables.
            </p>
          </div>
        </div>
        <div className="flex gap-4">
          <StepNumber>5</StepNumber>
          <div>
            <p className="font-medium">Start or schedule</p>
            <p className="text-sm text-text-2">
              Click <strong>Start</strong> to run immediately, or configure a schedule (e.g.
              09:15&ndash;15:30 Mon&ndash;Fri for NSE). The host auto-starts and auto-stops your
              strategy at the scheduled times, respecting the exchange's holiday calendar.
            </p>
          </div>
        </div>
      </div>
    </GuideSection>
  )

  // How It Works
  const howItWorks = (
    <GuideSection
      title="How It Works"
      meta="Process isolation, environment injection, and exchange-aware scheduling"
      bodyClassName="space-y-4 text-sm"
    >
      <div className="grid gap-3 xl:grid-cols-2">
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Process Isolation</p>
          <p className="text-text-2">
            Each strategy runs as a separate <code>subprocess.Popen</code> process with its own PID,
            memory, and file descriptors. A crash in one strategy cannot affect another or the host.
          </p>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Environment Injection</p>
          <p className="text-text-2">
            The host injects <code>OPENALGO_API_KEY</code>, <code>STRATEGY_ID</code>,{' '}
            <code>STRATEGY_NAME</code>, and <code>OPENALGO_STRATEGY_EXCHANGE</code> into each
            strategy's environment. Your <code>.env</code> variables (like <code>HOST_SERVER</code>,{' '}
            <code>WEBSOCKET_URL</code>) are also inherited.
          </p>
          <p className="text-text-2 mt-2">
            Set custom values during upload or open <strong>Parameters</strong> under a strategy's
            name. Changes apply only to that strategy on its next start. Remove a row to inherit the
            host value again. Values are saved as plain text, so keep secrets out of this form.
          </p>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Exchange-Aware Calendar</p>
          <p className="text-text-2">
            Each strategy is tagged with an exchange. The host uses that exchange's holiday calendar
            to gate scheduled start/stop &mdash; an MCX strategy keeps running on an NSE holiday
            during the MCX evening session, a CRYPTO strategy ignores all holidays.
          </p>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Logging</p>
          <p className="text-text-2">
            All <code>print()</code> output is captured in timestamped log files under{' '}
            <code>log/strategies/</code>. View them from the dashboard or via the Logs button on
            each strategy card.
          </p>
        </div>
      </div>
    </GuideSection>
  )

  // Environment Variables
  const envVars = (
    <GuideSection
      title="Environment Variables"
      meta="Variables available inside your strategy script"
      bodyClassName="space-y-5"
    >
      <div>
        <p className="font-medium mb-2">Injected by the Platform</p>
        <p className="text-sm text-text-2 mb-3">
          These are set directly on each strategy subprocess by the /python runner:
        </p>
        <div className={TABLE_WRAP}>
          <table className={cn(TABLE, VARIABLE_ROWS)}>
            <thead>
              <tr>
                <th>Variable</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <code>OPENALGO_API_KEY</code>
                </td>
                <td>Decrypted API key for this user</td>
              </tr>
              <tr>
                <td>
                  <code>STRATEGY_ID</code>
                </td>
                <td>Unique identifier for this strategy</td>
              </tr>
              <tr>
                <td>
                  <code>STRATEGY_NAME</code>
                </td>
                <td>Name of the strategy (as entered at upload)</td>
              </tr>
              <tr>
                <td>
                  <code>OPENALGO_STRATEGY_EXCHANGE</code>
                </td>
                <td>
                  Exchange picked at upload/edit (NSE / BSE / NFO / BFO / MCX / BCD / CDS / CRYPTO).
                  Read this so your trading calls match the calendar the host gates against
                </td>
              </tr>
              <tr>
                <td>
                  <code>OPENALGO_HOST</code>
                </td>
                <td>
                  Convenience fallback (<code>http://127.0.0.1:5000</code>). Prefer{' '}
                  <code>HOST_SERVER</code> instead
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div>
        <p className="font-medium mb-2">Inherited from .env</p>
        <p className="text-sm text-text-2 mb-3">
          Strategies inherit every variable from OpenAlgo's <code>.env</code> via{' '}
          <code>os.environ.copy()</code>. The key ones for connecting back to OpenAlgo:
        </p>
        <div className={TABLE_WRAP}>
          <table className={cn(TABLE, VARIABLE_ROWS)}>
            <thead>
              <tr>
                <th>Variable</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <code>HOST_SERVER</code>
                </td>
                <td>
                  REST host, e.g. <code>http://127.0.0.1:5000</code> &mdash; canonical name in{' '}
                  <code>.env</code>, prefer this in scripts
                </td>
              </tr>
              <tr>
                <td>
                  <code>WEBSOCKET_URL</code>
                </td>
                <td>
                  Full WebSocket URL, e.g. <code>ws://127.0.0.1:8765</code>
                </td>
              </tr>
              <tr>
                <td>
                  <code>WEBSOCKET_HOST</code>
                </td>
                <td>
                  WebSocket host component, e.g. <code>127.0.0.1</code>
                </td>
              </tr>
              <tr>
                <td>
                  <code>WEBSOCKET_PORT</code>
                </td>
                <td>
                  WebSocket port, e.g. <code>8765</code>
                </td>
              </tr>
              <tr>
                <td>
                  <code>FLASK_HOST_IP</code> / <code>FLASK_PORT</code>
                </td>
                <td>Flask binding address (available if you need raw components)</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div>
        <p className="font-medium mb-2">Recommended Pattern in Scripts</p>
        <CodeBlock code={envVarsSnippet} />
      </div>

      <Alert>
        <Info className="h-4 w-4" />
        <AlertTitle>Reading OPENALGO_STRATEGY_EXCHANGE is strongly recommended</AlertTitle>
        <AlertDescription>
          If your script hardcodes <code>exchange = "NSE"</code>, the host will still gate it
          correctly per its config (e.g. the host runs your script during the MCX evening session
          because <code>exchange=MCX</code>), but your{' '}
          <code>client.placeorder(exchange="NSE", ...)</code> calls will still send NSE orders
          &mdash; and the broker will reject them. Wiring the env var keeps host calendar and script
          orders aligned.
        </AlertDescription>
      </Alert>
    </GuideSection>
  )

  // Exchange-Aware Scheduling
  const scheduling = (
    <GuideSection
      title="Exchange-Aware Scheduling"
      meta="Each strategy's exchange drives which holiday calendar the host uses"
      bodyClassName="space-y-5"
    >
      <div className="space-y-3 text-sm">
        <p className="text-text-2">
          When you upload or edit a strategy, you pick an exchange. The host uses that exchange's
          calendar to decide whether to start/stop the strategy on any given day. This means:
        </p>
        <ul className="list-disc list-inside space-y-1 ml-2 text-text-2">
          <li>
            An <strong>MCX</strong> strategy keeps running on NSE/BSE holidays if MCX has a session
          </li>
          <li>
            A <strong>CRYPTO</strong> strategy ignores all holidays and weekends (24/7)
          </li>
          <li>
            <strong>SPECIAL_SESSION</strong> rows (Muhurat, DR-drill) override weekend rejects
            per-exchange
          </li>
        </ul>
      </div>

      <div>
        <p className="font-medium mb-2">Supported Exchanges</p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-sm">
          {exchanges.map((opt) => (
            <div key={opt.value} className="bg-raised px-3 py-2 rounded-md">
              <strong className="font-mono">{opt.value}</strong>
              {opt.description ? ` — ${opt.description}` : ''}
              {opt.window ? ` (${opt.window})` : ''}
              {opt.is_24x7 ? ' (no holidays)' : ''}
            </div>
          ))}
        </div>
        <p className="text-xs text-text-2 mt-2">
          Windows are read live from the market calendar DB, so an exchange timing change (for
          example the F&O close moving to 15:45) shows up here on its own. Per-date overrides
          (partial holidays, special sessions) come from the same DB and are applied by the
          scheduler.
        </p>
      </div>

      <div>
        <p className="font-medium mb-2">Schedule Intersection Rule</p>
        <p className="text-sm text-text-2 mb-3">
          The effective trading window is the <strong>intersection</strong> of your{' '}
          <code>start..stop</code> time and the exchange's session for that specific date.
        </p>
        <div className="bg-raised p-3 rounded-md text-sm space-y-1">
          <p>
            <strong>Example:</strong> MCX strategy scheduled 09:15&ndash;23:55
          </p>
          <p className="text-text-2">
            On 14-Apr-2026 (Ambedkar Jayanti), MCX has a partial holiday with an evening session
            17:00&ndash;23:55. The effective window becomes <strong>17:00&ndash;23:55</strong> (the
            intersection). You don't need to change the schedule for partial holidays.
          </p>
        </div>
      </div>

      <div>
        <p className="font-medium mb-3">Worked Examples</p>
        <div className={TABLE_WRAP}>
          <table className={cn(TABLE, SCENARIO_ROWS)}>
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Exchange</th>
                <th>Strategy Behavior</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td rowSpan={3}>
                  <strong>14-Apr-2026</strong>
                  <br />
                  <span className="text-xs">Ambedkar Jayanti</span>
                </td>
                <td>NSE / BSE / NFO</td>
                <td>Closed all day. Strategies paused at 00:01 IST</td>
              </tr>
              <tr>
                <td>MCX</td>
                <td>Open 17:00&ndash;23:55. MCX strategies auto-start at 17:00</td>
              </tr>
              <tr>
                <td>CRYPTO</td>
                <td>Unaffected (24/7)</td>
              </tr>
              <tr>
                <td rowSpan={3}>
                  <strong>8-Nov-2026</strong>
                  <br />
                  <span className="text-xs">Sunday Diwali Muhurat</span>
                </td>
                <td>NSE / BSE / NFO</td>
                <td>
                  SPECIAL_SESSION 14:20&ndash;15:30 (NFO to 15:40). Runs only inside that window,
                  despite being Sunday
                </td>
              </tr>
              <tr>
                <td>MCX</td>
                <td>SPECIAL_SESSION 14:20&ndash;15:30</td>
              </tr>
              <tr>
                <td>CRYPTO</td>
                <td>Unaffected (24/7)</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div>
        <p className="font-medium mb-2">How the Host Gates Strategies</p>
        <div className="space-y-2 text-sm text-text-2">
          <div className="bg-raised p-3 rounded-md">
            <strong>1. Cron job</strong> &mdash; Fires <code>start_&lt;sid&gt;</code> at your{' '}
            <code>start_time</code> on each day in <code>schedule_days</code>.
          </div>
          <div className="bg-raised p-3 rounded-md">
            <strong>2. Daily check (00:01 IST)</strong> &mdash; For each scheduled strategy, looks
            up <code>get_market_status(config["exchange"])</code>. If the exchange has no session
            today, the strategy is stopped and marked <code>paused_reason=holiday|weekend</code>.
          </div>
          <div className="bg-raised p-3 rounded-md">
            <strong>3. Per-minute enforcer</strong> &mdash; Same per-strategy check. When the
            exchange reopens (or a special session starts), previously-paused strategies are
            auto-resumed (unless <code>manually_stopped</code>).
          </div>
        </div>
      </div>

      {/* Drawn as an info note: a note, not a live alert, and its title is no new heading. */}
      <Alert variant="info" role="note">
        <Info className="h-4 w-4" />
        <p className="text-foreground mb-0.5 leading-5 font-medium">
          Smart Defaults When Uploading
        </p>
        <AlertDescription>
          Picking an exchange pre-fills sensible defaults: CRYPTO auto-selects all 7 days and
          00:00&ndash;23:59, MCX defaults to 09:00&ndash;23:55 weekdays, and equity exchanges
          default to 09:15&ndash;15:30 Mon&ndash;Fri.
        </AlertDescription>
      </Alert>
    </GuideSection>
  )

  // Sample Strategy
  const sample = (
    <GuideSection title="Sample Strategy: EMA Crossover">
      <p className="text-text-2 mb-3">
        WebSocket-driven EMA crossover with real-time SL/target monitoring. All config is
        overridable via env vars &mdash; works standalone and under the /python runner without
        edits. Full version at <code>examples/python/emacrossover_strategy_python.py</code>
      </p>
      <CodeBlock code={sampleStrategy} className="max-h-[32rem] overflow-y-auto" />
    </GuideSection>
  )

  // SDK Quick Reference
  const sdk = (
    <GuideSection title="OpenAlgo SDK Quick Reference" bodyClassName="space-y-4">
      <div className="grid gap-3 text-sm">
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Initialize Client</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client = api(api_key=API_KEY, host=API_HOST, ws_url=WS_URL)'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Place Order</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.placeorder(strategy, symbol, exchange, action, quantity, price_type, product)'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Historical Data</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.history(symbol, exchange, interval, start_date, end_date)'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">WebSocket (LTP)</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.connect(); client.subscribe_ltp(instruments, on_data_received=callback)'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Get Quotes</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.quotes(symbol="RELIANCE", exchange="NSE")'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Order Status</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.orderstatus(order_id=order_id, strategy=strategy_name)'}
          </code>
        </div>
        <div className="bg-raised p-3 rounded-md">
          <p className="font-medium mb-1">Positions / Holdings</p>
          <code className="text-foreground text-xs leading-5 break-words">
            {'client.positionbook()  |  client.holdings()'}
          </code>
        </div>
      </div>
      <p className="text-sm text-text-2">
        For complete SDK documentation, visit:{' '}
        <a
          href="https://docs.openalgo.in"
          target="_blank"
          rel="noopener noreferrer"
          className={LINK}
        >
          docs.openalgo.in
        </a>
      </p>
    </GuideSection>
  )

  // Directory Structure
  const directory = (
    <GuideSection title="Directory Structure">
      <pre className={PRE}>
        <code>{`strategies/
  scripts/          # Uploaded strategy files
  examples/         # Example strategies
  configs.json      # Strategy configurations (atomic write)
  README.md         # Detailed documentation
  RESOURCE_LIMITS.md

log/
  strategies/       # Strategy log files (per-strategy rotation)

examples/
  python/           # Standalone example scripts
    emacrossover_strategy_python.py  # Full EMA crossover sample`}</code>
      </pre>
    </GuideSection>
  )

  const faq = <GuideFaq />

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PyBand title="Python Strategy Guide" back />

      {/*
        Two columns from 1024: the walk-through at the left, the reference at the
        right. Below that the sections run in one column in source order. Each
        layout places the sections in the order it draws them, so Tab and a
        screen reader follow the screen.
      */}
      {twoColumns ? (
        <div className="bg-surface grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,26rem)] xl:grid-cols-[minmax(0,1fr)_32rem]">
          <div className={cn('min-w-0 border-r border-line', RULE)}>
            {intro}
            {quickStart}
            {howItWorks}
            {scheduling}
            {faq}
          </div>
          <div className="min-w-0">
            {envVars}
            {sample}
            {sdk}
            {directory}
          </div>
        </div>
      ) : (
        <div className="bg-surface flex min-w-0 flex-col">
          {intro}
          {quickStart}
          {howItWorks}
          {envVars}
          {scheduling}
          {sample}
          {faq}
          {sdk}
          {directory}
        </div>
      )}
    </div>
  )
}

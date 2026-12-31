import { Info } from 'lucide-react'
import { Link } from 'react-router'
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { StrategyStatusPill } from '../parts/StrategyStatusPill'
import { LINK, TABLE, TABLE_WRAP } from '../parts/styles'
import { GuideSection } from './GuideParts'

/** The guide's questions and answers, one open at a time. */
export function GuideFaq({ className }: { className?: string }) {
  return (
    <GuideSection title="Frequently Asked Questions" className={className} flush>
      <Accordion type="single" collapsible className="w-full">
        <AccordionItem value="logs">
          <AccordionTrigger className="text-left">How do I see my strategy logs?</AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-2">
            <p>
              All <code>print()</code> statements in your strategy are captured in log files.
            </p>
            <p>To view logs:</p>
            <ol className="list-decimal list-inside space-y-1 ml-2">
              <li>
                Click the <strong>Logs</strong> button on your strategy card
              </li>
              <li>Select a log file from the list (newest first)</li>
              <li>
                Enable <strong>Auto-refresh</strong> to see live updates while running
              </li>
            </ol>
            <p className="text-sm">
              Log files are stored in: <code>log/strategies/</code>. Per-strategy limits: max {'{'}
              STRATEGY_LOG_MAX_FILES{'}'} files, {'{'}STRATEGY_LOG_MAX_SIZE_MB{'}'} MB total,
              retained for {'{'}STRATEGY_LOG_RETENTION_DAYS{'}'} days. Override these in{' '}
              <code>.env</code>.
            </p>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="scheduling">
          <AccordionTrigger className="text-left">How does scheduling work?</AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>
              Every strategy has a schedule that controls when the host automatically starts and
              stops it.
            </p>

            <div className="space-y-2">
              <p className="font-medium">Schedule Configuration:</p>
              <ul className="list-disc list-inside space-y-1 ml-2">
                <li>
                  <strong>Exchange:</strong> Drives the holiday calendar (NSE / MCX / CRYPTO / etc.)
                </li>
                <li>
                  <strong>Start Time:</strong> When the strategy auto-starts (IST, 24-hour format)
                </li>
                <li>
                  <strong>Stop Time:</strong> When to auto-stop (IST, 24-hour format)
                </li>
                <li>
                  <strong>Days:</strong> Which days to run (can include weekends for special
                  sessions)
                </li>
              </ul>
            </div>

            <div className="bg-raised p-3 rounded-md space-y-2 text-sm">
              <p className="font-medium">Example Schedules:</p>
              <ul className="list-disc list-inside space-y-1 ml-2">
                <li>NSE EMA strategy: 09:15&ndash;15:30, Mon&ndash;Fri</li>
                <li>MCX evening strategy: 17:00&ndash;23:55, Mon&ndash;Fri</li>
                <li>CRYPTO arb: 00:00&ndash;23:59, all 7 days</li>
              </ul>
            </div>

            <Alert>
              <Info className="h-4 w-4" />
              <AlertTitle>Holiday &amp; Weekend Protection</AlertTitle>
              <AlertDescription>
                The host checks each strategy's exchange calendar before starting it. An NSE
                strategy won't start on NSE holidays, even if scheduled. Weekend strategies are
                blocked unless the calendar has a SPECIAL_SESSION row for that exchange on that
                date, or the exchange is CRYPTO (always open).
              </AlertDescription>
            </Alert>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="status-indicators">
          <AccordionTrigger className="text-left">
            What do the status indicators mean?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>Each strategy displays a status badge showing its current state:</p>

            <div className="space-y-2">
              <div className="flex items-center gap-3 p-2 bg-raised rounded-md">
                <StrategyStatusPill status="running" className="shrink-0" />
                <span className="text-sm">Strategy is actively running and executing trades</span>
              </div>
              <div className="flex items-center gap-3 p-2 bg-raised rounded-md">
                <StrategyStatusPill status="scheduled" className="shrink-0" />
                <div className="text-sm">
                  <p>Strategy is waiting and will start on its own at the scheduled time</p>
                  <p className="text-xs text-text-2 mt-1">
                    Shows context: "Starts today at 9:15 IST" or "Next: Mon, Tue at 9:15 IST"
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-3 p-2 bg-raised rounded-md">
                <StrategyStatusPill status="manually_stopped" className="shrink-0" />
                <span className="text-sm">
                  Strategy was manually stopped &mdash; won't auto-start until you click Start
                </span>
              </div>
              <div className="flex items-center gap-3 p-2 bg-raised rounded-md">
                <StrategyStatusPill status="paused" className="shrink-0" />
                <span className="text-sm">
                  Strategy is paused due to market holiday for its exchange
                </span>
              </div>
              <div className="flex items-center gap-3 p-2 bg-raised rounded-md">
                <StrategyStatusPill status="error" className="shrink-0" />
                <span className="text-sm">Strategy encountered an error and crashed</span>
              </div>
            </div>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="start-stop">
          <AccordionTrigger className="text-left">How does Start and Stop work?</AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <div className="bg-raised p-3 rounded-md">
              <p className="text-foreground font-medium">Start Button</p>
              <ul className="list-disc list-inside space-y-1 ml-2 mt-2 text-sm">
                <li>
                  <strong>Within schedule:</strong> Strategy starts running immediately
                </li>
                <li>
                  <strong>Outside schedule:</strong> Strategy waits, and its status changes to
                  "Scheduled"
                </li>
                <li>
                  Button changes to <strong>Cancel</strong> once it is scheduled
                </li>
              </ul>
            </div>

            <div className="bg-raised p-3 rounded-md">
              <p className="text-loss font-medium">Stop Button (when running)</p>
              <ul className="list-disc list-inside space-y-1 ml-2 mt-2 text-sm">
                <li>Stops the running strategy process (SIGTERM)</li>
                <li>Sets "manually stopped" flag &mdash; won't auto-start</li>
                <li>Status shows "Manual Stop"</li>
              </ul>
            </div>

            <div className="bg-raised p-3 rounded-md">
              <p className="text-foreground font-medium">Cancel Button (when scheduled)</p>
              <ul className="list-disc list-inside space-y-1 ml-2 mt-2 text-sm">
                <li>Cancels the scheduled auto-start</li>
                <li>Sets "manually stopped" flag</li>
                <li>Click Start again to schedule it once more</li>
              </ul>
            </div>

            <div className="bg-raised p-3 rounded-md text-sm">
              <p className="font-medium">Use Cases</p>
              <ul className="list-disc list-inside space-y-1 ml-2 mt-2">
                <li>
                  <strong>Evening setup:</strong> Click Start at night, strategy runs at 9:15 AM
                  next day
                </li>
                <li>
                  <strong>Vacation mode:</strong> Click Stop, strategy stays off until you return
                </li>
                <li>
                  <strong>Testing:</strong> Edit schedule to test now, then revert schedule after
                </li>
              </ul>
            </div>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="special-sessions">
          <AccordionTrigger className="text-left">
            What about special trading sessions (Muhurat, Budget Day)?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>
              Exchanges occasionally conduct special sessions on holidays or weekends. The
              exchange-aware calendar handles these automatically:
            </p>

            <div className="space-y-2 text-sm">
              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">Automatic Handling (Recommended)</p>
                <ol className="list-decimal list-inside space-y-1 ml-2 mt-2">
                  <li>
                    Go to{' '}
                    <Link to="/admin/holidays" className={LINK}>
                      Admin &rarr; Holidays
                    </Link>
                  </li>
                  <li>
                    Add a <strong>SPECIAL_SESSION</strong> row for the date and exchange with the
                    session timing (e.g. Muhurat: NSE 14:20&ndash;15:30)
                  </li>
                  <li>
                    Ensure the relevant day (Sat/Sun) is in your strategy's{' '}
                    <code>schedule_days</code>
                  </li>
                  <li>
                    The host auto-starts the strategy within the special session window &mdash; no
                    schedule edits needed, no need to revert afterward
                  </li>
                </ol>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">Manual Override</p>
                <p className="mt-1">
                  Log in to OpenAlgo before the session, wait for master contracts to download, and
                  click <strong>Start</strong> manually. Click <strong>Stop</strong> when the
                  session ends.
                </p>
              </div>
            </div>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="master-contract">
          <AccordionTrigger className="text-left">
            Why does my strategy need master contracts?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-2">
            <p>
              Master contracts contain the symbol mappings required by your broker. Strategies
              cannot start until master contracts are downloaded.
            </p>
            <p>Master contracts are automatically downloaded when you:</p>
            <ol className="list-decimal list-inside space-y-1 ml-2">
              <li>Log in to OpenAlgo</li>
              <li>Wait for the download to complete (shown in header)</li>
            </ol>
            <p className="text-sm">
              If you see "Waiting for master contracts", just wait a moment after login.
            </p>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="resource-limits">
          <AccordionTrigger className="text-left">Are there resource limits?</AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>
              On Linux/macOS, per-strategy resource limits prevent buggy scripts from crashing
              OpenAlgo. On Windows, these are not enforced at the OS level.
            </p>
            <div className={TABLE_WRAP}>
              <table className={TABLE}>
                <thead>
                  <tr>
                    <th>Resource</th>
                    <th>Default Limit</th>
                    <th>Override (.env)</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Memory (virtual)</td>
                    <td>1024 MB</td>
                    <td>
                      <code>STRATEGY_MEMORY_LIMIT_MB</code>
                    </td>
                  </tr>
                  <tr>
                    <td>CPU time (cumulative)</td>
                    <td>3600 seconds</td>
                    <td>Hardcoded</td>
                  </tr>
                  <tr>
                    <td>Open file descriptors</td>
                    <td>256</td>
                    <td>Hardcoded</td>
                  </tr>
                  <tr>
                    <td>Max processes</td>
                    <td>256</td>
                    <td>Hardcoded</td>
                  </tr>
                  <tr>
                    <td>Log files per strategy</td>
                    <td>10 files</td>
                    <td>
                      <code>STRATEGY_LOG_MAX_FILES</code>
                    </td>
                  </tr>
                  <tr>
                    <td>Log size per strategy</td>
                    <td>50 MB</td>
                    <td>
                      <code>STRATEGY_LOG_MAX_SIZE_MB</code>
                    </td>
                  </tr>
                  <tr>
                    <td>Log retention</td>
                    <td>7 days</td>
                    <td>
                      <code>STRATEGY_LOG_RETENTION_DAYS</code>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="text-sm">
              A typical EMA/crossover strategy uses about 130 MB of RAM and a handful of file
              descriptors. The memory limit counts reserved address space, which is several times
              the RAM in use, so do not set it below 512 MB: a strategy that imports the OpenAlgo
              SDK does not start under 256 MB. The CPU limit is counted per run and a strategy that
              reaches it is ended with nothing written to its log. See{' '}
              <code>strategies/RESOURCE_LIMITS.md</code> for the measurements.
            </p>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="restart">
          <AccordionTrigger className="text-left">
            What happens if I restart OpenAlgo?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>OpenAlgo handles restarts gracefully:</p>
            <ul className="list-disc list-inside space-y-1 ml-2">
              <li>Strategy configurations are saved to disk and persist</li>
              <li>Schedules are automatically re-created for all strategies</li>
              <li>Stale "running" flags are cleaned up on startup</li>
              <li>Strategies will auto-start at their next scheduled time</li>
            </ul>

            <Alert>
              <Info className="h-4 w-4" />
              <AlertTitle>Manual Stop Persists</AlertTitle>
              <AlertDescription>
                If you manually stopped a strategy before the restart, it stays stopped. The{' '}
                <code>manually_stopped</code> flag persists and the strategy won't auto-start until
                you click Start.
              </AlertDescription>
            </Alert>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="migration">
          <AccordionTrigger className="text-left">
            I upgraded to exchange-aware /python. What do I need to do?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>
              <strong>No data migration required.</strong> On the first restart after upgrading,{' '}
              <code>load_configs()</code> writes <code>"exchange": "NSE"</code> into any legacy
              entry missing the field.
            </p>
            <ul className="list-disc list-inside space-y-1 ml-2">
              <li>No strategy is force-restarted or force-stopped by the upgrade</li>
              <li>Legacy strategies keep running gated on NSE</li>
              <li>
                Strategies that trade MCX/CRYPTO need a <strong>one-time UI edit</strong>: Schedule
                &rarr; pick the correct exchange &rarr; Save
              </li>
              <li>
                <code>manually_stopped</code> strategies stay manually stopped
              </li>
              <li>
                Rolling back to the previous code ignores the new <code>exchange</code> field
                &mdash; forward-compatible
              </li>
            </ul>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="best-practices">
          <AccordionTrigger className="text-left">
            Best practices for writing strategies
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-2">
            <ul className="list-disc list-inside space-y-2 ml-2">
              <li>
                <strong>Read config from env vars</strong> &mdash; Use <code>os.getenv()</code> with
                sensible fallbacks so the same script works standalone and under the /python runner
              </li>
              <li>
                <strong>Read OPENALGO_STRATEGY_EXCHANGE</strong> &mdash; Wire the exchange from the
                host so your orders match the calendar
              </li>
              <li>
                <strong>Use print() for logging</strong> &mdash; All output goes to log files
              </li>
              <li>
                <strong>Handle exceptions</strong> &mdash; Wrap critical code in try/except
              </li>
              <li>
                <strong>Add sleep intervals</strong> &mdash; Don't spam API calls, use{' '}
                <code>time.sleep()</code>
              </li>
              <li>
                <strong>Handle KeyboardInterrupt</strong> &mdash; The host sends SIGTERM to stop
                strategies; clean up open positions in the handler
              </li>
              <li>
                <strong>Test with small quantities</strong> &mdash; Start with 1 share/lot
              </li>
              <li>
                <strong>Monitor logs initially</strong> &mdash; Watch the first few runs closely
              </li>
            </ul>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="add-libraries">
          <AccordionTrigger className="text-left">
            How do I add new libraries like TA-Lib, pandas-ta, etc.?
          </AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <p>
              If your strategy needs additional Python libraries, install them in OpenAlgo's
              environment.
            </p>

            <div className="space-y-4">
              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium mb-2">Using UV (Recommended)</p>
                <ol className="list-decimal list-inside space-y-1 ml-2 text-sm">
                  <li>
                    Open <code>pyproject.toml</code> and add your library to the{' '}
                    <code>dependencies</code> section
                  </li>
                  <li>
                    Run <code>uv sync</code> in the openalgo directory
                  </li>
                  <li>Restart OpenAlgo</li>
                </ol>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium mb-2">Using Regular Python venv</p>
                <ol className="list-decimal list-inside space-y-1 ml-2 text-sm">
                  <li>
                    Add your library to <code>requirements.txt</code>
                  </li>
                  <li>
                    Activate your venv and run <code>pip install -r requirements.txt</code>
                  </li>
                  <li>Restart OpenAlgo</li>
                </ol>
              </div>
            </div>

            <Alert>
              <Info className="h-4 w-4" />
              <AlertTitle>TA-Lib Installation Note</AlertTitle>
              <AlertDescription>
                TA-Lib requires the underlying C library to be installed first. On Mac:{' '}
                <code>brew install ta-lib</code>
                {' | '}
                On Ubuntu: <code>sudo apt-get install libta-lib-dev</code>
              </AlertDescription>
            </Alert>
          </AccordionContent>
        </AccordionItem>

        <AccordionItem value="troubleshooting">
          <AccordionTrigger className="text-left">Troubleshooting common issues</AccordionTrigger>
          <AccordionContent className="text-text-2 space-y-3">
            <div className="space-y-2 text-sm">
              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">
                  Strategy didn't run on a partial holiday (e.g. MCX evening on NSE holiday)
                </p>
                <ul className="list-disc list-inside space-y-1 ml-2 mt-1">
                  <li>
                    Open the strategy &rarr; Schedule &rarr; confirm <strong>Exchange</strong> is
                    set to the right market (legacy strategies default to NSE)
                  </li>
                  <li>
                    Confirm the date has a row in Admin &rarr; Holidays with the partial-open window
                    for your exchange
                  </li>
                  <li>Confirm your schedule overlaps the calendar window &mdash; they intersect</li>
                </ul>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">
                  Orders rejected with "market closed" while strategy is running
                </p>
                <p className="mt-1">
                  Your script's hardcoded <code>exchange="NSE"</code> doesn't match the host's{' '}
                  <code>exchange="MCX"</code>. Read <code>OPENALGO_STRATEGY_EXCHANGE</code> in your
                  script (see Environment Variables above).
                </p>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">Strategy ran on a Sunday/Saturday unexpectedly</p>
                <p className="mt-1">
                  That's by design &mdash; the calendar's SPECIAL_SESSION row overrides the weekend
                  reject. To opt out, remove Sat/Sun from <code>schedule_days</code>.
                </p>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">Strategy crashed with MemoryError</p>
                <p className="mt-1">
                  The per-strategy memory limit was exceeded. Check if your strategy loads large
                  datasets. Increase <code>STRATEGY_MEMORY_LIMIT_MB</code> in <code>.env</code> or
                  optimize memory usage.
                </p>
              </div>

              <div className="bg-raised p-3 rounded-md">
                <p className="font-medium">OPENALGO_API_KEY not set</p>
                <p className="mt-1">
                  Make sure you have generated an API key at{' '}
                  <Link to="/apikey" className={LINK}>
                    API Key
                  </Link>
                  . The /python runner injects it automatically from the database.
                </p>
              </div>
            </div>
          </AccordionContent>
        </AccordionItem>
      </Accordion>
    </GuideSection>
  )
}

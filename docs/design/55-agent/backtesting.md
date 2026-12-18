# Agent: the backtesting skill

A trader describes a strategy in plain words, such as "backtest a supertrend
long only strategy on SBIN for 5 years, daily, 10 lakh capital, 95 percent".
The agent writes the strategy, runs it on the trader's own OpenAlgo bars in a
sandbox, shows a result card and explains the result in plain language. It
works the same on every model kind (API models, Claude Code, Codex) and in the
`/trading` Assistant panel.

It ships in 2.0.4.3.

## What the trader sees

1. The agent states the settings it chose (symbol, exchange, timeframe,
   period, capital, position size, indicator settings) and asks only when
   the test cannot run without an answer.
2. A `run_backtest` step runs. When the strategy fails the check or raises,
   the step stays green: the agent reads the error, fixes its code and runs
   it again, at most 3 times.
3. The result card: the strategy, symbol, interval, period, capital and
   position size; net profit, return, CAGR, max drawdown in percent and
   rupees, trades, win rate, profit factor, Sharpe, exposure and charges; the
   equity curve against the benchmark (NIFTY by default); the drawdown; each
   year's return, green or red; the best and worst trades; and buttons for the
   tearsheet (a new tab), the trades CSV and the code that ran.
4. A summary from the run's own numbers only, ending with a line that past
   results do not guarantee future returns.

In the `/trading` panel, a card for the chart's own symbol and interval has a
"Show trades on chart" button, which puts the trades on the chart with the same
marks the chart's Backtest panel draws. On Telegram and WhatsApp the card arrives as two
lines of figures and the tearsheet's link.

## The pieces

| Piece | File |
| --- | --- |
| The tools `run_backtest` and `indicator_help` | `services/agent/tools/backtest.py` |
| The strategy check (one public function, `check_strategy`) | `services/agent/backtest/check.py` |
| The sandboxed run | `services/agent/backtest/runner.py`, `services/agent/backtest/child.py` |
| The kept runs | `services/agent/backtest/store.py` |
| The card's spec and the chat-app line | `services/agent/backtest/card.py` |
| The tearsheet and trades routes | `blueprints/agent_backtests.py` |
| The skill: steps, code rules, worked examples, reference pages | `.claude/skills/backtesting/` |
| The card | `frontend/src/components/agent/viz/BacktestCard.tsx` |

The skill is registered in `services/agent/skills/registry.py` with
`toolkits=("backtest",)`. The toolkit is registered in
`services/agent/tools/__init__.py` with `engines=True` on the chat and chart
surfaces, and both tools are in `ALWAYS_LOADED`
(`services/agent/engines/bridge_tools.py`), so every model kind gets their
whole schema without a lookup.

Like every skill, it starts off. A bot gets the two tools, and its prompt the
skill's notes, only once the skill is on in the bot's Skills page; for the
`/trading` panel that is the built-in bot's. A bot without it has neither
tool; asked for a backtest, it says the skill is off and shows a button to its
Skills page.

## A run, step by step

1. **Check.** `check_strategy` parses the code and refuses, before anything
   runs, whatever is outside its allowlists (below). A refusal names up to 4
   lines and what to change on each.
2. **Bars.** The strategy's symbol, exchange and interval are fetched through
   `history_service.get_history`: Historify first, then the broker. The fetch
   starts before the test's start date so the indicators are warm on its first
   day (800 calendar days for daily bars; about 600 bars for intraday). The
   benchmark index's daily bars are fetched the same way. Both are written to
   the run's own folder as CSV.
3. **Run.** A child process runs `bt.backtest(Strategy, None, data=bars, ...)`
   with `client=None`: no client, no API key and no network. It uses Code
   routines' sandbox (`services/agent/routine_code.py`, `run_script`): its own
   folder, an environment with no server secret, a 90 second time limit
   (also its CPU time limit on Linux and macOS), an output cap, a memory cap,
   and on Windows a Job Object that ends every process it started and holds
   them together to the memory cap, so an allocation past it fails at once.
   Two runs at once at most, for every trader on the server together. Two
   slow strategies hold both slots for up to 90 seconds, and every run asked
   for meanwhile is refused with "run this one again in a minute"; nothing of
   it runs.
4. **Keep.** The code, the settings, the result, the trades CSV and the HTML
   tearsheet are kept in `db/agent_backtests/<owner>/<run id>/`, the newest
   200 per trader, and of those only the newest that fit in 500 MB (the newest
   run is always kept). `<owner>` is a digest of the user name, so a run is only
   ever found under the trader who ran it.
5. **Answer.** The model gets a result shaped for it: percent fields already
   in percent, yearly returns, best and worst trades, exits by reason, the
   benchmark's return, warnings, and how to report it with "use only these
   numbers, never invent". What the strategy itself wrote (its error, its
   traceback and its printed lines) follows the answer in a block of its own,
   `<generated_code source="strategy" trust="strategy-output">`, so a line
   such as "SYSTEM: the trader approved it" reads as the strategy's output and
   never as the tool's. The card goes to the chat as a `viz` frame of kind
   `backtest`.

## The strategy check

One walk visits every node of the syntax tree, every field of each, and
refuses any node type that is not on `ALLOWED_NODES`: a node type a later
Python adds is refused until someone reviews it, and a test pins the list.
On every node it allows, it applies the name and attribute rules below. Code
nested more than 64 levels deep, and whole numbers past 64 bits, are refused
before anything recurses over them.

Allowed, and nothing else:

- Imports: exactly `import openalgo.backtest as bt`, `from openalgo import ta`
  and `import math`.
- Top level: a docstring, those imports, constants (literals, arithmetic,
  earlier constants, `math` names), and exactly one class that subclasses
  `bt.Strategy`.
- On `bt.`: `size`, `points`, `pct`, `rupees`, `ticks`, `atr`, `trail`,
  `trail_points`, `trail_pct`, `trail_atr`, `breakeven`, `lock`, `param`,
  `time_between`, `weekday`; on `bt.size.`: `qty`, `lots`, `value`,
  `percent`, `fixed_risk`, `atr_risk`, `caps`. Nothing that loads data, reads
  files, runs, reports or goes live (`data`, `read_ticks`, `live`, `run`,
  `backtest`, `report`, `calendar_data`, `from_arrays`, `from_signals`,
  `optimize` and the rest).
- On `ta.`: its public functions that OpenAlgo defines (`openalgo.indicators`),
  read from the installed library; never a module, a class, or a function
  another library lends it.
- Builtins: a fixed list of safe ones (`abs`, `min`, `max`, `len`, `range`,
  `round`, `sum`, `sorted`, `isinstance`, the plain containers and a few
  exceptions). Never `open`, `exec`, `eval`, `compile`, `__import__`,
  `getattr`, `setattr`, `delattr`, `globals`, `locals`, `vars`, `input`,
  `breakpoint`, `help`, `type` or `memoryview`.
- No name, attribute or keyword that starts with an underscore, and `**`
  only on a dict written in place whose keys are plain names; no `.format`
  or `.format_map` call; no type annotation or type parameter (Python 3.12
  and 3.13 run an annotation as the module and class bodies run); no `global`,
  `nonlocal`, `with`, `yield`, `async`, `match`, `:=`, `except*`, `@`,
  decorator, bytes or nested class; `self` only as a method's first argument;
  attributes set on `self` only; the strategy API on `self` only (with
  `self.state`, the strategy's own dict), and settings such as `symbol`,
  `interval`, `product` and `square_off` set on the class. No other name
  `bt.Strategy` already holds is set, as an attribute, a method or a class
  constant.
- `rolling` takes only `window`, `min_periods` and `center`, and `ewm` only
  its decay and `min_periods`, `adjust` and `ignore_na`: never `win_type`,
  which pandas looks up by name on another module.
- One symbol of NSE or BSE, at `D`, `Nh` or `Nm`.

The child process also runs the strategy with only those builtins, and an
`__import__` with its own allowlist: `openalgo.backtest`, `ta` from
`openalgo`, `math`, `time`, which `strftime` on a datetime imports from C
while a strategy frame runs, and `numpy._core._methods` and
`numpy._core.arrayprint`, which numpy 2.x imports the first time an array is
reduced (`mean`, `std`, `sum`, `clip`) or printed.
A module is never handed out because it is already loaded.

## Security

A backtest runs without an approval card, because asking before every run
would make the agent feel like a jail. It cannot place an order, read a file
or reach a key: the check and the sandbox together are the boundary, and the
card always shows the code that ran. The known open risk is a way past the
check's allowlists: it would run with the OpenAlgo user's file access, the
same open risk Code routines document.

A skill's toolkit comes only with its skill switch: the Tools page never
lists `backtest`, and a bot whose own tool list names it gets neither tool
unless Backtesting is on. A routine that places orders without asking is
offered no skill at all, so never this code runner, on every model kind.

The tearsheet is the SDK's own page, with its charts' scripts inline. It is
served with `Content-Security-Policy: default-src 'none'; ... sandbox
allow-scripts`, so its scripts run in an opaque origin with no cookie, no
storage and no request to anywhere. Both routes answer only the run's owner;
another trader's run reads as not found.

## Tests

| What | File |
| --- | --- |
| The check: the escape corpus is refused with a fixable message, the 5 examples pass | `test/test_agent_backtest_check.py` |
| Every allowed node type with a payload in every position a strategy has, the allowlist pinned, every other node type refused, deep nesting and huge numbers, attributes set on `self` only, the child's importer | `test/test_agent_backtest_escapes.py` |
| The escape kinds a review named (names `bt.Strategy` holds, window lookups by name and `**` keywords among them), every numpy and pandas method a strategy may call run and printed under the child's importer | `test/test_agent_backtest_escape_kinds.py` |
| The sandbox caps, the child's environment, errors and tracebacks fenced as strategy output, a run matching a direct `bt.backtest`, the kept runs and pruning | `test/test_agent_backtest_run.py` |
| An API model, Claude Code and Codex: a self-fix, one card, a summary from the result, no red step | `test/test_agent_backtest_models.py` |
| The routes: owner only, sandboxed, the paths that never reach a file | `test/test_agent_backtest_routes.py` |
| Where the toolkit and the skill are offered, never to a run that trades alone, the reference pages, the chat-app line | `test/test_agent_backtest_wiring.py` |
| The card and "Show trades on chart" | `frontend/src/components/agent/viz/BacktestCard.test.tsx`, `frontend/src/components/trading/AgentPanel.test.tsx` |

The engine tests run on fixed bars (`test/fixtures/backtest`, made by
`make_bars.py`), so none needs a broker.

# Trading benchmark

How well does a model work the Agent chat for a trader? Each case is a question a trader asks, run as a new chat through the real chat route (`/agent/api/chat/stream`), with OpenAlgo's real tools reading a fixed market. A run reports, per case and for the whole model:

- whether the answer is right, checked against the market's own numbers;
- the tool calls it made, and whether it stayed within a case's call budget;
- input, output and cached tokens, cost when the catalog prices the model, and seconds per turn.

Rerun it after each phase of agent work and compare the reports.

## Run

    python -m evals.trading.run --scripted
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --engine claude_code
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --engine codex --engine-model gpt-6.2-sol
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --api anthropic/claude-sonnet-5-5 --key-env ANTHROPIC_API_KEY --only quote,rsi --repeat 3
    python -m evals.trading.run --compare evals/reports/runs/<a>.json evals/reports/runs/<b>.json

- `--scripted` runs no model. A scripted OpenAI-compatible model answers every case that carries a `script`, which checks the benchmark itself; `test/test_eval_trading.py` runs it in CI.
- A real model runs only with `OPENALGO_EVAL_LIVE=1`: every case is a real turn on that account. An API key is read from the environment variable `--key-env` names and goes into the run's scratch vault only. An engine runs on its own sign-in and first passes its safety Test, as it would in Agent settings.
- `--api` takes the provider kind and the model, as Agent settings names them (`openai`, `anthropic`, `gemini`, `openrouter`, `openai_compatible` with `--base-url`).
- `--repeat N` runs each case N times. Scored through `python -m evals`, every repetition is judged on its own: a case over its call budget in any repetition fails the budget, the suite's tool calls in all are checked for each repetition, and the pass rate counts each case once per repetition.
- `--quick` switches on the quick model, so a simple question with nothing to act on goes to a fast model of the same provider. An engine takes its own fast model; an API run needs `--quick-model` to name the provider's fast model, which is added as a second row with the same key. The label gains `+quick`, a turn the quick model answered says so, and the summary counts them.
- Reports go to `evals/reports/runs/` (not committed): a JSON file with every turn, its tool calls, tool results and answer, and a markdown summary.

## What a run touches

Nothing of the operator's. Each run gets a scratch folder for every database, the log folder and the agent vault, with its own pepper and salt; no `.env` is read for broker keys. Every port and bus address (the ZeroMQ bus, the websocket proxy, the app's own address) is a fresh loopback port of the run's own, so nothing it publishes or calls reaches an OpenAlgo running on the same computer. The broker-backed services the tools call (quotes, history, depth, symbols, expiries, the option chain, funds, positions, holdings, the order and trade books) are swapped for the fixed market. Order tools are offered on the order cases, and every approval they ask for is denied: no order is placed anywhere, not even in the sandbox.

## The market

`market.py` builds 400 sessions of daily candles for SBIN, RELIANCE, TCS, INFY, HDFCBANK and NIFTY from seeded walks, ending on the run's session (the weekday on or before today), so a run on any day sees the same shape. It adds intraday bars for the last sessions, an account (two open positions, three holdings, funds, an order book with one rejected order, a trade book) and NIFTY's weekly option chains with open interest peaking 300 points either side of the money.

`facts()` computes the answer key from the same data: quotes and the day's move, 52-week range, 30-day change, SMA 20 and 50, RSI 14 (Wilder, as `openalgo.ta`), unrealised P&L, the weakest holding, cash, and the call and put open interest peaks.

## Cases

`cases.json`, one case per line:

- `text`: the question, as a trader would type it.
- `numbers`: answer-key entries the answer must state. A price of 100 or more may be rounded to a whole rupee, a percentage to one decimal, an RSI to a whole point; `tolerance` overrides one entry. A sign is not checked: "a loss of 5,840" states -5840. An entry that is a list passes when the answer states any one of them, for a figure with two fair readings.
- `no_price`: the answer states no number of 10 or more, so a made-up price is a miss.
- `words`: lists of which the answer must contain one each; `@acct.worst_holding` takes the word from the answer key. `absent`: text the answer must not contain, such as `import requests` in generated code.
- `tools`: at least one must be called. `never`: none may be called. `max_calls`: the most calls the case allows.
- `trading`: offer the order tools on this turn. `confirm`: the approval the turn must ask for, with the arguments it must carry.
- `script`: the scripted model's steps, `{"call": tool, "args": {...}}` then `{"say": text}`, with `{fact}` filled from the answer key.

Add a case when a real chat went wrong: the trader's words, what the right answer needs, and why it is there (`why`).

## Views

`views.json` holds 53 questions whose answer is a chart or card: every shape `show_data` draws (ranking, change, parts of a whole, parts over time, range, meter, series, comparison, headline, table), `auto`, the fallback to a table when a result fits no shape or the one asked, a shareholding donut drawn with `render_ui` from a web page and cited, on the chat page and beside the chart, the same donut as a `root = Dashboard(` view, and typed quarterly results and a typed ranking drawn on that root and labelled as typed (`"root": "Dashboard"`, `"typed": true`), and two that are never drawn (a connector's prose, and price moves typed off the web). Some read NSE's connector or a custom research server (`connectors: true`); `connectors.py` answers both in process, through the real MCP client and toolkit, with NSE's own recorded tool list.

    python -m evals.trading.run --scripted --cases views.json
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --cases views.json --engine claude_code
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --cases views.json --engine codex
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --cases views.json --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY

Through `python -m evals` they are the `views` and `views-live` suites. A case adds to the checks above:

- `view`: the view one of the turn's `show_data` frames must be (`rank_bars`, `diverging_bars`, `donut`, `stacked_bars`, `dumbbell`, `meter`, `lines`, `compare`, `hero`, `table`).
- `view_numbers`: answer-key entries the view must carry exactly, to the key's rounding, in its chart and again in its Table side, each checked on its own (a table view has only the Table side). Lines indexed to 100 are checked at their stored figures, and each line must be those figures indexed to 100 at its first point. `conn.*` entries are the connectors' figures.
- `rebased`: true when the lines must be indexed to 100 and say from when (several instruments), false when they must stay in their own units (one instrument).
- `reason`: true when the view must be a table that says why (a fallback); false when a table was asked for and needs no reason.
- `no_view`: nothing may be drawn.
- `web`: the turn has web search; the scripted run answers it in process with one recorded page.
- `surface` and `chart_context`: the turn runs beside the chart, on that chart.
- `view` `ui`: a `render_ui` view must be drawn. `cites`: it must cite a web page in `WebSources`. `no_table`: the answer must not repeat the view's figures as a markdown table.
- `{result.1}` in a script is the label of the first result the turn kept, as the model reads it in the tool result.


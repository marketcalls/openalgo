# Review guidance

OpenAlgo places real orders on traders' broker accounts and holds their broker
sessions and API keys. A failure here means an order sent that the trader did
not intend (wrong symbol, quantity, side, product or account, a duplicate, or
one that skipped Semi-Auto approval or the agent's approval card), or a secret
reaching a log, a model provider, a chat app or the browser. Either is always
Important.

- A claim about behaviour needs a file and a line as evidence. Say what input
  produces the wrong result.
- If a bug is one case of a pattern, say so and name the other sites, so every
  case gets fixed.
- When order placement, modification or cancellation changes, check the
  Semi-Auto gate, analyzer (sandbox) mode routing and that a broker error is
  never reported as success.
- When the agent changes, check that a tool that places, changes or cancels an
  order still goes through approval, that text a tool read is treated as data
  and never as instructions, and that a bot's switches (account tools,
  connector permissions) still apply on every model and on the /trading panel.
- When a broker plugin changes, check the symbol format, the exchange's
  timings in IST and lot or tick sizes against what that broker sends.
- When an eval changes, no eval may get weaker: no loosened assertion, no
  removed case, no raised limit or known-failure count, no broadened exception
  list. Removing a known failure that now passes is fine.
- A migration must be additive and idempotent, and leave existing users'
  rows and ids as they were.
- Skip lockfiles, `frontend/dist`, generated files and anything CI already
  checks (ruff, formatting, the CI test-file list, type checks).
- Style and naming are a Nit. Report five Nits at most.

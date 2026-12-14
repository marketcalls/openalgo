# 35 - Development And Testing

## Toolchain

| Area | Current tool |
|---|---|
| Python environment | uv, Python >=3.12 |
| Python lint/format | Ruff |
| Python tests | pytest 9.1 with 60-second default timeout |
| Frontend install | npm with `frontend/package-lock.json` |
| Frontend lint/format | Biome |
| Frontend unit/a11y | Vitest 4, Testing Library, axe |
| Browser tests | Playwright |
| Security | Bandit, pip-audit, Trivy, detect-secrets tooling |

## Backend Commands

```bash
uv sync --dev
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The default pytest configuration discovers `test/test_*.py` and applies verbose output plus `--timeout=60`. Some tests require a configured/running application or broker-like state; CI therefore runs an explicit credential-free subset rather than the entire tree.

Because each job names its files, a new test file runs nowhere until a job names it. `scripts/check_ci_test_files.py`, a blocking step in `backend-lint`, reads every pytest command in `.github/workflows/`, expands the globs they use, and fails while a `test_*.py` file under `test/` is in no command and not listed in `scripts/ci_test_files_not_run.txt`. Each listed file has one reason: `manual` (in `test/conftest.py`'s `collect_ignore`: a diagnostic that calls a running app, a broker or the operator's key), `script` (no pytest tests) or `unreviewed` (never named by a job; it may pass or fail). A listed file that CI now runs, or that no longer exists, fails the check too, so the list only shrinks.

Focused example:

```bash
uv run pytest test/test_scalping_risk_monitor.py -v
```

## Frontend Commands

Run from `frontend/`:

```bash
OPENUI_TELEMETRY_DISABLED=1 npm ci
npm run lint
npm run test:run
npm run test:coverage
npm run build
npm run e2e -- --project=chromium
```

Playwright starts Vite on port 5173. Its local configuration defines Chromium, Firefox, WebKit, Mobile Chrome, and Mobile Safari; CI currently invokes Chromium only.

## Main CI Workflow

`.github/workflows/ci.yml` currently runs:

- Backend Ruff checks (marked continue-on-error for existing broker warnings).
- An explicit credential-free backend pytest subset, and a check that every test file is in it or listed as deliberately not run.
- Real Gunicorn boot/shutdown tests for eventlet and gthread, eventlet fallback tests, gthread source gates, the complete Linux gthread migration suite, and portable concurrency tests on Windows/macOS/Linux ARM64.
- Frontend Biome lint, TypeScript/Vite build, Vitest, coverage, and Chromium E2E.
- Production frontend bundle upload and main-branch auto-commit.
- Native amd64 and arm64 Docker builds beside the tests, Kaleido/Chromium smoke test on PRs, and on main, once the test jobs pass, manifest assembly under `latest` and the commit SHA and a Trivy scan.

`.github/workflows/ci-runner-retry.yml` re-runs the failed jobs of a CI run when every one of them was cancelled because GitHub found no runner for it (macOS arm64 capacity). A job that started and failed is never re-run.

A green workflow does not prove the full backend suite, all broker adapters, or all security findings are clean because several checks are intentionally non-blocking.

The production-worker migration suite must pass on Linux before a commit or pull request. Its workflow command is:

```bash
uv sync
uv pip install "gunicorn>=25.0,<26" "eventlet==0.41.2"
.venv/bin/python -m pytest test/test_gthread_*.py -o addopts="" --timeout=120 -rs
```

Use Linux/WSL with the checkout on its Linux filesystem. Windows skips most Gunicorn/systemd cases; a green portable run does not verify those production paths. Keep code correct under eventlet, gthread and the standard-threaded development server.

Server code is written and reviewed with the `gthread` skill (`.claude/skills/gthread/`). Before pushing, run the two static gthread gates (check-then-act and sleeps) on the changed files, and the portable suite the `gthread-platforms` jobs run:

```bash
uv run python scripts/gthread_gates.py path/to/changed.py ...   # seconds; also checks the reviewed lists for stale entries
uv run python scripts/gthread_portable.py                        # the platform jobs' own file list and options, on any OS
uv run python scripts/gthread_portable.py --part 2/3             # one CI part; --list prints the files
```

`scripts/lint_changed.py` and the pre-commit hook run the gates on every changed Python file and print the gate's own advice. In CI a finding fails `gthread-gates`, which scans the whole tree (`scripts/gthread_gates.py --tree`), and `backend-lint-changed` when it is in a changed file; a stale reviewed entry fails both. No test reads the real reviewed lists or scans the tree. Every past gthread CI failure, grouped by cause with its fix, is in the skill's `references/ci-failure-patterns.md`.

## Scheduled Security Workflow

`.github/workflows/security.yml` runs weekly and on demand. It is the only place Bandit, pip-audit and npm audit run: none of them is part of the per-push CI. It uploads Bandit SARIF/JSON, pip-audit JSON and npm audit JSON, and warns when pip-audit or npm audit wrote no report. A fallback creates valid empty SARIF when Bandit's formatter fails, while the JSON artifact retains actual findings.

## Test Selection By Change

| Change | Minimum evidence |
|---|---|
| REST schema/resource | Validation, invalid key, success/service mock, mode behavior |
| Broker adapter | Common broker integration runner plus adapter-specific mapping/stream tests |
| Order service | Live/analyzer/semi-auto paths and event publication |
| Database schema | Fresh initialization and upgrade from a partial/existing file |
| WebSocket | Protocol/unit tests plus connection cleanup and subscription behavior |
| React page | Unit interaction test, build, and relevant Playwright flow |
| Long-lived worker | Start/stop/restart, failure isolation, resource cleanup |
| Documentation route change | REST inventory parity and local-link check |

## Broker Integration Testing

Broker behavior cannot be proven by generic service tests alone. Use `test/test_broker_integration.py`, `test/test_broker_protocol.py`, and the common runner/documentation introduced for adapters, then exercise authenticated broker paths in an appropriate environment without committing credentials.

## Generated Output

Do not hand-edit `frontend/dist`. Build source changes with `npm run build`; main CI owns the committed production bundle update.

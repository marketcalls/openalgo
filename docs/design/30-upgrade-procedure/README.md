# 30 - Upgrade Procedure

## Knowing A Release Is Out

OpenAlgo checks GitHub for its latest release when it starts and every 12 hours after (`services/update_check`). When a newer release is out:

- the dashboard header shows a `v<version> available` badge (`Update` on phones, an arrow icon from md to 2xl where the tabs need the room). Its panel lists the release name and date, the first few points of the release notes as plain text, the steps to update this install, and links to the release notes and the [upgrade guide](https://docs.openalgo.in/installation-guidelines/getting-started/upgrade). **Not now** hides it until the next release;
- the log says so once per start;
- the alert channels send one message per release, in the **OpenAlgo updates** group on `/alerts` (see [alerts](../../alerts.md)).

The version is the one the release name starts with (`v2.0.4.3`), since release tags are slugs, and is compared number by number with `utils/version.py`. The release notes' first points are kept as plain text with every link and address taken out, so the only link a chat message carries is the release page (and the upgrade guide). The steps follow how this copy was installed (`utils/install_kind.py`):

| Install | Told apart by | Steps |
|---------|---------------|-------|
| Docker, Podman or Kubernetes | `/.dockerenv`, `/run/.containerenv`, or `KUBERNETES_SERVICE_HOST` | `./docker-run.sh pull` and `restart`, or `git pull` and `docker compose build --no-cache` then `up -d`; on Podman or Kubernetes, the new image and a restart or rollout |
| Termux | `TERMUX_VERSION`, or `/data/data/com.termux` | back up `db/`, `git pull`, `uv sync`, `uv run upgrade/migrate_all.py`, restart |
| Ubuntu server | a git checkout under `/var/python` on Linux | `sudo bash install/update.sh` |
| Git checkout | a `.git` folder | `bash install/update.sh` (`install\update.bat` on Windows), restart |
| Downloaded copy | no `.git` folder | download, copy `.env`, `db/`, `strategies/` and `keys/` across, `uv sync`, migrate, restart |

The request sends nothing about the install (a fixed `User-Agent`, no version), waits at most 10 seconds, and runs on its own background task, never in a request. A failed check shows nothing and tries again an hour later. OpenAlgo never downloads or installs a release itself. Set `OPENALGO_UPDATE_CHECK = 'False'` in `.env` and restart to turn it off: no request is made. A `.env` without the line keeps it on.

OpenAlgo Desktop has updates of its own and does not run this check.

## Supported Update Path

Use `install/update.sh` for an existing native/server installation or a local checkout. The script detects the current deployment layout and branch; do not replace it with ad hoc database initialization commands.

```bash
cd /path/to/openalgo
bash install/update.sh
```

For Docker deployments, use the update procedure that belongs to the installed Compose layout. Preserve the bind-mounted `.env` and `db/` volume.

## What The Native Script Does

`install/update.sh` performs seven phases:

1. Stop the systemd service for a detected server deployment.
2. Copy known database files into `db/backup_<timestamp>/`.
3. Stash tracked local modifications and pull the current Git branch.
4. Compare `.env` with `.sample.env`, preserve existing secrets, and harden older installs.
5. Update Python dependencies with `uv` and ensure Gunicorn/eventlet for server mode.
6. Fix server permissions and run `upgrade/migrate_all.py`.
7. Restart systemd/nginx, or finish local development setup.

The migration runner executes an ordered, idempotent list of targeted scripts. Database modules also use idempotent table initialization during application startup. OpenAlgo does not expose a `database.init_all_databases()` helper.

## Backup Requirements

Before an upgrade, back up `.env`, the signing keys in `keys/` (shared by Remote MCP and device sign-in), strategy files, and all six configured stores:

```text
db/openalgo.db
db/logs.db
db/latency.db
db/health.db
db/sandbox.db
db/historify.duckdb
```

The current updater's automatic loop copies `openalgo.db`, `logs.db`, `latency.db`, `sandbox.db`, and `historify.duckdb`; it does not include `health.db`. Copy `health.db` separately when retaining health history matters. This limitation should remain explicit until the updater is changed.

## Environment Review

The updater keeps an existing `.env` and reports names that are present in `.sample.env` but missing locally. Review those values after every upgrade. Never replace production `APP_KEY`, `API_KEY_PEPPER`, `FERNET_SALT`, OAuth signing keys, or broker credentials with sample placeholders. Device sign-in has no `.env` keys: its settings are in the database, and any `DEVICE_AUTH_*` lines left from a pre-release build are ignored.

If no `.env` exists, the script creates one from `.sample.env` and generates fresh `APP_KEY` and `API_KEY_PEPPER` values. That is recovery behavior, not a way to rotate secrets on an existing installation.

## Frontend Build

Local mode builds the React bundle only when `frontend/dist` is absent and npm is available. Server operators should verify the bundle after frontend changes and build explicitly when needed:

```bash
cd frontend
OPENUI_TELEMETRY_DISABLED=1 npm ci
npm run build
```

Then restart the application service.

## Migration Runner

Run the complete migration set for an existing installation with the supported
upgrade-directory command:

```bash
cd upgrade
uv run migrate_all.py
cd ..
```

The master command applies changes and has no `--status` preview mode;
unsupported options are rejected before migrations start. The runner preserves
the historical warning handling of legacy best-effort scripts, but a required
schema migration failure is counted as failed and makes the master command exit
non-zero. Do not start the newer application code after a non-zero exit. Fix the
reported cause and run the same command again; migrations are idempotent.
The native Linux updater, Windows updater, Docker startup entrypoint, and the
Linux/Windows `docker-run` migration helpers all propagate that non-zero result
and stop before restarting or reporting successful completion.

`migrate_device_auth.py` (OpenAlgo 2.0.3.7) is required. It creates the device
sign-in tables, the settings table empty, so device sign-in stays off after the
upgrade until an admin turns it on in Admin, Device sign-in. `migrate_chart_sync.py`
is not required, because the app also creates its tables at startup.

`upgrade/rotate_pepper.py` is deliberately excluded from automatic migration because rotating `API_KEY_PEPPER` has authentication and ciphertext consequences. It is an explicit operator action, and it signs out every device signed in through device sign-in, whose codes and refresh tokens are digests keyed to the pepper.

## Verification

After updating:

1. Confirm the systemd/container process is healthy.
2. Open `/auth/app-info` and verify the expected application version.
3. Sign in, reconnect the broker if needed, and confirm master-contract readiness.
4. Exercise a read-only API call and a WebSocket authentication/subscription in the intended mode.
5. If the mobile or TV app is used, turn device sign-in on in Admin, Device sign-in, confirm the page says On, and sign a device in.
6. Review `log/errors.jsonl`, service logs, and migration output.
7. Confirm the React bundle loads without stale-chunk errors.

Swagger UI is disabled; `/api/docs` is not a verification endpoint. Use [`docs/api`](../../api/README.md) for maintained request contracts.

## Rollback

Stop the service, restore the exact pre-upgrade Git revision and the matching backup files, restore `.env`/keys if they changed, reinstall dependencies for that revision, and restart. Do not restore one database selectively when a migration changed related state across stores.

If the service was switched to the web server launcher (the optional gthread web server, see [`docs/gthread`](../../gthread/README.md)), run `sudo bash install/switch-worker.sh --restore` **before** restoring an older revision. The switched service starts through `install/openalgo-gunicorn.sh`, which releases before the launcher do not contain, so after the rollback it would fail to start. `--restore` puts back the service file saved before the switch and sets `OPENALGO_WORKER_CLASS` in `.env` back to eventlet.

Local changes stashed by the updater are not restored automatically. Review `git stash list` and apply them deliberately after the upgraded tree is stable.

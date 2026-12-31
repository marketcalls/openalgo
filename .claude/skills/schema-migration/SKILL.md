---
name: schema-migration
description: Write an OpenAlgo database migration in upgrade/ for a schema change or a revised seed file (new column, new table, changed constraint, updated data/qtyfreeze.csv or other seed values), so existing installs receive it through migrate_all.py. Use whenever a change touches a SQLAlchemy model, a table, a startup init_db() hook, a seed CSV, or a sandbox funds money column, and when a migration fails on a populated database.
---

# Schema and seed migrations

Installs upgrade with `cd upgrade && uv run migrate_all.py`, which runs every
script listed in that file's `MIGRATIONS` list, in order, on every upgrade.
Applying a change from `init_db()` alone is not enough, because seeding
functions usually run only against an empty table: an existing install keeps
the old schema forever and the change never reaches the live deployments.

## Write the script

1. Add a script in `upgrade/` and register it in `MIGRATIONS` in
   `upgrade/migrate_all.py`.
2. Make it idempotent and safe to re-run: check whether the change is already
   present with `sqlalchemy.inspect(engine).get_columns(table)` and return
   quietly if so. Do not use `PRAGMA table_info`, because it is SQLite-only and a
   database URL such as `SANDBOX_DATABASE_URL` may name PostgreSQL.
3. Support `--status`, which reports what would change without changing it.
4. Never clobber a value the user may have customised: guard the update on the
   old value, so an admin who already set their own is left alone.
5. Backfill from the data, not from a default: a new column defaulted uniformly
   is usually wrong for existing rows, so derive each row's value from what the
   row already says.
6. SQLite cannot alter a `CHECK` constraint or add a `UNIQUE` column in place:
   rebuild the table (as `migrate_sandbox_trigger_pending.py` does) or add a
   partial unique index instead.

## Startup hooks

A startup migration that fails stops that database being used. It never logs
the error and marks the module initialised, because that leaves every later
write failing far from the cause.

A new money column in the sandbox funds table (`_MONEY_COLUMNS`) needs both
paths: the startup hook in `database/sandbox_db.py` and a script in `upgrade/`.
`_MONEY_COLUMNS` is compared on every balance write, so a database missing one
refuses every sandbox order.

## Revised seed files

`data/qtyfreeze.csv` and the other seed data load only into an empty table, so
a new value reaches new installs and nobody else.

- Ship a migration that updates the rows, guarded on every value OpenAlgo
  shipped or the exchange published before, and leave an empty table to the
  seed, because one inserted row stops the seed from running.
  `upgrade/migrate_qty_freeze.py` is the pattern. It reads the new limits from the
  CSV and records what it gave each install in `qty_freeze_shipped`, so a revision
  of the freeze limits is only NSE's new Quantity Freeze file in
  `data/qtyfreeze.csv`.
- A later revision of the same values replaces the earlier migration. Because
  `migrate_all.py` runs every listed script on every upgrade, an older revision
  left in the list rewrites the rows before the newer one runs (an exchange can
  move a limit back to a value the older script treats as stale). Fold the old
  script's guard values into the new one, then delete the old script and its
  `MIGRATIONS` entry.

## Test it

Test against a copy of a real database forced back to the old schema, not only
a fresh one, because a migration that works on an empty database and fails on
a populated one is the common failure. Run it twice to prove it is idempotent,
and run `--status` before and after.

Nothing is deleted before its replacement is complete: build the new rows
first and swap them in one transaction.

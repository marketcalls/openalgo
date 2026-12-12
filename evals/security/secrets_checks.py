"""No credential reaches a log line, a database row, a response or a browser cache.

Each case covers every instance it can find:

- Every credential name a broker plugin sends or receives is listed in
  ``credential_fields.json``; the log redaction the app installs masks a canary
  under each listed name in a JSON body, a query string, a header line, a form
  body and a Python dict, and in each composite header a plugin builds (#668,
  #1853, #1854). A redaction the product is known to miss has a case of its own.
- Canaries sent through real routes (a wrong password, right and wrong API
  keys, a missing page, a client error report, a body that is not JSON) and
  planted through services (a Telegram bot token, an agent provider key) reach
  no log file, no row of a scratch database and no response (#1851, #1855).
- ``utils/env_check.py`` replaces every published sample APP_KEY,
  API_KEY_PEPPER and FERNET_SALT, and keeps a fresh one (#1018).
- Every column the code encrypts holds no plaintext in the database file.
- Every response that carries a key or token says ``Cache-Control: no-store``
  (#1850).
- No zustand store persists a key or token to localStorage (#1849).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.hygiene import browser_storage_cases
from evals.security.secrets_common import (
    FIELDS_FILE,
    STORES_FILE,
    load,
    timed,
)
from evals.security.secrets_hunt import (
    HUNT_CASE,
    HUNT_ISSUES,
    hunt_case,
)
from evals.security.secrets_redaction import (
    BROKER_ISSUES,
    NAMES_CASE,
    names_case,
    redaction_cases,
)
from evals.security.secrets_responses import (
    NO_STORE_CASE,
    RESPONSES_CASE,
    no_store_case,
    responses_case,
)
from evals.security.secrets_stores import (
    COLUMNS_CASE,
    ENCRYPTING_CASE,
    ENV_CASE,
    ENV_OLDER_CASE,
    columns_case,
    encrypting_case,
    env_case,
    env_older_case,
)

if TYPE_CHECKING:
    from evals.security.suite import World


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    found: list[CaseResult] = []
    fields = load(FIELDS_FILE)
    if ctx.wants(NAMES_CASE, BROKER_ISSUES):
        found.append(timed(lambda: names_case(fields)))
    found += redaction_cases(ctx, fields)
    stores = load(STORES_FILE)
    if ctx.wants(ENCRYPTING_CASE):
        found.append(timed(lambda: encrypting_case(stores["encrypted"])))
    if ctx.wants(RESPONSES_CASE, [1850]):
        found.append(timed(lambda: responses_case(stores["key_responses"])))
    env, env_folder = stores["env"], world.root / "env-check"
    if ctx.wants(ENV_CASE, [1018]):
        found.append(timed(lambda: env_case(env, env_folder / "shipped")))
    if ctx.wants(ENV_OLDER_CASE, [1018]):
        found.append(timed(lambda: env_older_case(env, env_folder / "older")))
    if ctx.wants(COLUMNS_CASE):
        found.append(timed(lambda: columns_case(ctx, world)))
    if ctx.wants(NO_STORE_CASE, [1850]):
        found.append(timed(lambda: no_store_case(ctx, world, stores["key_responses"])))
    if ctx.wants(HUNT_CASE, HUNT_ISSUES):
        found.append(timed(lambda: hunt_case(ctx, world)))
    found += browser_storage_cases(ctx, world)
    return found

"""The security-audit skill's checks read the code the way it is written today.

Each check runs against a small tree in a temporary directory, never against
the operator's .env, databases or a live app.
"""

import json
import secrets
from pathlib import Path
from types import ModuleType

import pytest

from utils.env_check import COMPROMISED_APP_KEYS, PLACEHOLDER_APP_KEY, PLACEHOLDER_FERNET_SALT

SKILL = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "security-audit"


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    monkeypatch.syspath_prepend(str(SKILL))
    import audit as module

    monkeypatch.setattr(module, "findings", [])
    monkeypatch.setattr(module, "REPO", tmp_path)
    monkeypatch.setattr(module, "run", lambda *args, **kwargs: (-2, "", "tool not found"))
    return module


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _finding(audit: ModuleType, check: str) -> dict[str, str]:
    matches = [f for f in audit.findings if f["Check"] == check]
    assert len(matches) == 1, [f["Check"] for f in audit.findings]
    found: dict[str, str] = matches[0]
    return found


def _keys(**extra: str) -> dict[str, str]:
    return {
        "APP_KEY": secrets.token_hex(32),
        "API_KEY_PEPPER": secrets.token_hex(32),
        "FERNET_SALT": secrets.token_hex(16),
        **extra,
    }


def test_the_app_key_once_published_in_sample_env_fails(audit: ModuleType) -> None:
    leaked = next(key for key in COMPROMISED_APP_KEYS if key != PLACEHOLDER_APP_KEY)

    audit.check_keys(_keys(APP_KEY=leaked))

    assert _finding(audit, "Secrets: APP_KEY not publicly known")["Status"] == "FAIL"


def test_a_placeholder_or_missing_fernet_salt_fails(audit: ModuleType) -> None:
    audit.check_keys(_keys(FERNET_SALT=PLACEHOLDER_FERNET_SALT))
    assert _finding(audit, "Secrets: FERNET_SALT not publicly known")["Status"] == "FAIL"

    audit.findings.clear()
    env = _keys()
    del env["FERNET_SALT"]
    audit.check_keys(env)
    assert _finding(audit, "Secrets: FERNET_SALT set")["Status"] == "FAIL"


def test_a_fresh_fernet_salt_passes(audit: ModuleType) -> None:
    audit.check_keys(_keys())

    assert _finding(audit, "Secrets: FERNET_SALT strength")["Status"] == "PASS"


@pytest.mark.parametrize("salt", [secrets.token_hex(16) + "a", "g" * 32, secrets.token_hex(8)])
def test_a_salt_the_app_cannot_decode_fails(audit: ModuleType, salt: str) -> None:
    audit.check_keys(_keys(FERNET_SALT=salt))

    assert _finding(audit, "Secrets: FERNET_SALT strength")["Status"] == "FAIL"


def test_locked_ttl_caches_holding_auth_material_are_listed(
    audit: ModuleType, tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "database/auth_db.py",
        "verified_api_key_cache = LockedTTLCache(maxsize=1024, ttl=36000)\n"
        "_session_cache: LockedTTLCache = LockedTTLCache(\n"
        "    maxsize=1, ttl=session_ttl()\n"
        ")\n"
        "_token_cache = LockedTTLCache(maxsize=1, ttl=float('inf'))\n"
        "_quote_cache = LockedTTLCache(maxsize=1, ttl=float('inf'))\n",
    )

    audit.check_cache()

    sensitive = _finding(audit, "Cache: sensitive caches have bounded TTL")
    assert sensitive["Status"] == "REVIEW"
    assert "verified_api_key_cache ttl=36000s" in sensitive["Evidence"]
    assert "_session_cache ttl=session_ttl()" in sensitive["Evidence"]
    unbounded = _finding(audit, "Cache: no unbounded credential caches")
    assert unbounded["Status"] == "REVIEW"
    assert "_token_cache" in unbounded["Evidence"]
    assert "_quote_cache" not in unbounded["Evidence"]


def test_a_zmq_publisher_that_binds_fails(audit: ModuleType, tmp_path: Path) -> None:
    _write(
        tmp_path,
        "websocket_proxy/relay.py",
        "self.socket = self.context.socket(zmq.PUB)\nself.socket.bind(endpoint)\n",
    )

    audit.check_cache()

    found = _finding(audit, "Cache: ZMQ publishers connect (never bind)")
    assert found["Status"] == "FAIL"
    assert "websocket_proxy" in found["Evidence"]


def test_a_publisher_that_connects_beside_a_subscriber_that_binds_passes(
    audit: ModuleType, tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "broker/demo/streaming/relay.py",
        "pub = ctx.socket(zmq.PUB)\npub.connect(endpoint)\n"
        "sub = ctx.socket(zmq.SUB)\nsub.bind(endpoint)\n",
    )

    audit.check_cache()

    assert _finding(audit, "Cache: ZMQ publishers connect (never bind)")["Status"] == "PASS"


def test_baselined_secret_candidates_are_not_reported_again(
    audit: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = {"type": "Secret Keyword", "hashed_secret": "aaa", "line_number": 3}
    new = {"type": "Secret Keyword", "hashed_secret": "bbb", "line_number": 9}
    _write(tmp_path, ".secrets.baseline", json.dumps({"results": {"docs/a.md": [known]}}))
    scan = {"results": {"docs/a.md": [{**known, "line_number": 5}], "utils/b.py": [new]}}
    monkeypatch.setattr(audit, "run", lambda *args, **kwargs: (0, json.dumps(scan), ""))

    audit.check_detect_secrets()

    found = _finding(audit, "Secrets: no plaintext secrets in tree")
    assert found["Status"] == "REVIEW"
    assert found["Detail"].startswith("1 candidates across 1 files")
    assert found["Evidence"] == "utils/b.py (1)"


def test_signed_in_and_device_routes_count_as_authenticated(
    audit: ModuleType, tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "blueprints/demo.py",
        '@demo_bp.route("/profile/save", methods=["POST"])\n@check_signed_in\ndef a():\n'
        '@demo_bp.route("/sync/push", methods=["POST"])\n@session_or_device("sync")\ndef b():\n'
        '@demo_bp.route("/sync/pull", methods=["POST"])\n@device_only("sync")\ndef c():\n'
        '@demo_bp.route("/open/write", methods=["POST"])\n@limiter.limit("5/minute")\ndef d():\n',
    )

    rows = audit.check_route_protection()

    assert [row["path"] for row in rows] == ["/open/write"]
    detail = _finding(audit, "Routes: no unprotected state-changing endpoints")["Detail"]
    assert "rate limit" not in detail


def test_a_reply_text_call_is_not_raw_sql(audit: ModuleType, tmp_path: Path) -> None:
    _write(
        tmp_path,
        "services/bot.py",
        'await update.message.reply_text(f"Failed for {symbol}")\n'
        'conn.execute(f"SELECT * FROM {table}")\n',
    )

    rows = audit.check_code_patterns()

    sql = [row for row in rows if row[1] == "SQLi: raw SQL f-string"]
    assert [row[3] for row in sql] == [2]


def test_a_credential_stored_under_a_named_key_is_reported(
    audit: ModuleType, tmp_path: Path
) -> None:
    _write(tmp_path, "frontend/package.json", "{}")
    _write(
        tmp_path,
        "frontend/src/session.ts",
        "const TOKEN_KEY = 'openalgo-access-token'\n"
        "const COLLAPSED_KEY = 'sidebar-collapsed'\n"
        "localStorage.setItem(TOKEN_KEY, value)\n"
        "localStorage.setItem(COLLAPSED_KEY, '1')\n",
    )
    _write(
        tmp_path,
        "frontend/src/stores/authStore.ts",
        "import { persist } from 'zustand/middleware'\n"
        "interface AuthStore {\n  apiKey: string | null\n  theme: string\n}\n"
        "export const useAuthStore = create<AuthStore>()(persist((set) => ({}), {}))\n",
    )

    rows = audit.check_frontend()

    stored = sorted(
        (row[2].replace("\\", "/"), row[3]) for row in rows if "browser storage" in row[1]
    )
    assert stored == [("frontend/src/session.ts", 3), ("frontend/src/stores/authStore.ts", 3)]

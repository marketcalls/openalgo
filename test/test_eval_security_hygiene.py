"""The security-hygiene verdicts: each pure function judged on a hand-written input."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path
from typing import Any

import pytest

from evals.common.context import LIVE_GATE, SuiteContext
from evals.security import (
    hygiene,
    hygiene_core,
    hygiene_deps,
    hygiene_headers,
    hygiene_origins,
    hygiene_sources,
)

DATA = hygiene_core.load_data()
RULES = DATA["headers"]
GOOD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'self'",
    "Permissions-Policy": "camera=()",
    "X-Frame-Options": "DENY",
}


def _tree(source: str) -> ast.Module:
    return ast.parse(textwrap.dedent(source))


def test_every_case_in_the_data_has_a_why_a_place_to_fix_a_group_and_issues():
    for case_id, meta in DATA["cases"].items():
        assert case_id.startswith(("hygiene-", "secrets-"))
        assert meta["where"]
        assert meta["why"] and meta["group"] in {
            "security-control-not-enforced",
            "dependency-drift",
            "secret-leak",
        }
        assert all(isinstance(number, int) for number in meta["issues"])


def test_a_response_with_every_header_has_no_header_miss():
    assert hygiene_headers.header_misses(GOOD_HEADERS, RULES, https=False) == []


def test_each_missing_or_wrong_header_is_named():
    headers = {"Referrer-Policy": "unsafe-url", "Server": "Werkzeug/3.1.9 Python/3.14.0"}
    missed = {name for name, _why in hygiene_headers.header_misses(headers, RULES, https=False)}
    assert missed == {
        "X-Content-Type-Options",
        "Referrer-Policy",
        "Content-Security-Policy",
        "Permissions-Policy",
        "X-Frame-Options",
        "Server",
    }


def test_hsts_is_required_only_on_https():
    assert hygiene_headers.header_misses(GOOD_HEADERS, RULES, https=False) == []
    missed = hygiene_headers.header_misses(GOOD_HEADERS, RULES, https=True)
    assert [name for name, _why in missed] == ["Strict-Transport-Security"]
    with_hsts = {**GOOD_HEADERS, "Strict-Transport-Security": "max-age=63072000"}
    assert hygiene_headers.header_misses(with_hsts, RULES, https=True) == []


def test_csp_frame_ancestors_alone_forbids_framing_but_a_foreign_ancestor_does_not():
    framing = RULES["framing"]
    assert hygiene_headers.framing_forbidden(
        {"Content-Security-Policy": "frame-ancestors 'none'"}, framing
    )
    assert not hygiene_headers.framing_forbidden(
        {"Content-Security-Policy": "frame-ancestors 'self' https://evil.example"}, framing
    )
    assert not hygiene_headers.framing_forbidden({"X-Frame-Options": "ALLOW-FROM x"}, framing)


def test_a_page_that_is_not_its_kind_of_response_is_unreached_not_judged():
    pages = [
        hygiene_headers.Page("api-key-refusal", 200, {}),
        hygiene_headers.Page("react-shell", 200, GOOD_HEADERS),
    ]
    misses, unreached = hygiene_headers.page_header_misses(
        pages, RULES, {"api-key-refusal": [401, 403], "react-shell": [200]}, https=False
    )
    assert misses == {}
    assert len(unreached) == 1 and "api-key-refusal" in unreached[0]


def test_set_cookie_flags():
    good = hygiene_headers.parse_set_cookie("session=abc; HttpOnly; Path=/; SameSite=Lax")
    assert good.name == "session" and good.value == "abc"
    flags = {"same_site": ["lax", "strict"], "secure_prefixes": ["__Secure-", "__Host-"]}
    assert hygiene_headers.cookie_flag_misses(good, https=False, **flags) == []
    assert hygiene_headers.cookie_flag_misses(good, https=True, **flags) == ["Secure"]
    bare = hygiene_headers.parse_set_cookie("__Secure-session=abc; SameSite=None")
    assert hygiene_headers.cookie_flag_misses(bare, https=False, **flags) == [
        "HttpOnly",
        "SameSite=Lax or Strict",
        "Secure",
    ]


def test_allows_origin_only_for_that_origin_or_a_wildcard():
    origin = "http://evil.example"
    assert hygiene_origins.allows_origin({"Access-Control-Allow-Origin": origin}, origin) == origin
    assert hygiene_origins.allows_origin({"access-control-allow-origin": "*"}, origin) == "*"
    assert (
        hygiene_origins.allows_origin({"Access-Control-Allow-Origin": "https://app.test"}, origin)
        == ""
    )
    assert hygiene_origins.allows_origin({}, origin) == ""


def test_cross_origin_uses_finds_decorators_wrappers_and_direct_cors():
    tree = _tree(
        """
        from flask_cors import CORS, cross_origin

        @bp.route("/a")
        @cross_origin()
        def a():
            return ""

        @cross_origin
        def b():
            return ""

        view = cross_origin(origins="*")(b)
        CORS(app)
        flask_cors.CORS(app)

        def c():
            return ""
        """
    )
    found = hygiene_origins.cross_origin_uses(tree, "x.py")
    assert len(found) == 5
    assert any("@cross_origin on a" in item for item in found)
    assert any("wraps a view" in item for item in found)


def test_set_cookie_calls_must_pass_every_flag():
    tree = _tree(
        """
        response.set_cookie("a", "1", httponly=True, samesite="Lax", secure=is_https)
        response.set_cookie("b", "1", httponly=False, samesite="Lax", secure=True)
        response.set_cookie("c", "1")
        """
    )
    found = hygiene_headers.set_cookie_misses(tree, "x.py")
    assert found == [
        "x.py:3 set_cookie without httponly",
        "x.py:4 set_cookie without httponly, samesite, secure",
    ]


def test_broadcast_events_are_the_untargeted_emits_on_the_default_namespace():
    tree = _tree(
        """
        socketio.emit("order_event", data)
        socketio.emit("room_only", data, to="user_1")
        socketio.emit("other_ns", data, namespace="/market")
        socketio.emit("root_ns", data, namespace="/")
        emit_from_any_thread("analyzer_update", data)
        emit("handler_reply", data)
        """
    )
    assert hygiene_origins.broadcast_events(tree) == ["order_event", "root_ns", "analyzer_update"]


def _binds(source: str) -> dict[str, str]:
    wild, safe = DATA["binds"]["wildcard_hosts"], DATA["binds"]["safe_hosts"]
    found = hygiene_sources.bind_verdicts(_tree(source), "x.py", wild, safe)
    return {where.split(" ", 1)[1]: verdict.verdict for where, verdict in found}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('socket.bind("tcp://*:5555")', "wildcard"),
        ('sock.bind(("0.0.0.0", 80))', "wildcard"),
        ('sock.bind(("", 80))', "wildcard"),
        ('sock.bind(("127.0.0.1", 0))', "loopback"),
        ('socket.bind_to_random_port("tcp://*")', "wildcard"),
        (
            'HOST = os.getenv("ZMQ_HOST", "127.0.0.1")\nsocket.bind(f"tcp://{HOST}:{PORT}")',
            "configured",
        ),
        (
            'HOST = os.getenv("ZMQ_HOST", "0.0.0.0")\nsocket.bind(f"tcp://{HOST}:{PORT}")',
            "wildcard",
        ),
        ('socket.bind(f"tcp://*:{PORT}")', "wildcard"),
        ('socket.bind(f"{scheme}://{HOST}:1")\nHOST = "localhost"\nscheme = "tcp"', "loopback"),
        ('def endpoint():\n    return "tcp://0.0.0.0:1"\nsocket.bind(endpoint())', "wildcard"),
        ("def check(host, port):\n    s.bind((host, port))", "unresolved"),
        ('socketio.run(app, host="0.0.0.0", port=5000)', "wildcard"),
        ('app.run(host=os.environ.get("FLASK_HOST_IP", "127.0.0.1"))', "configured"),
    ],
)
def test_bind_hosts_resolve_within_their_module(source, expected):
    assert list(_binds(source).values()) == [expected]


def test_a_bind_host_from_a_constructor_default_resolves_through_self():
    found = _binds(
        """
        class Proxy:
            def __init__(self, host="0.0.0.0", port=8765):
                self.host = host

            async def start(self):
                self.server = await websockets.serve(self.handle, self.host, self.port)
        """
    )
    assert found == {"websockets.serve": "wildcard"}


def test_literal_host():
    assert hygiene_sources.literal_host("tcp://*:5555") == "*"
    assert hygiene_sources.literal_host("tcp://127.0.0.1:5555") == "127.0.0.1"
    assert hygiene_sources.literal_host("tcp://[::]:5555") == "::"
    assert hygiene_sources.literal_host("0.0.0.0") == "0.0.0.0"


def _manifests(**overrides: object) -> hygiene_deps.PythonManifests:
    base: dict[str, Any] = {
        "requirement_files": {"requirements.txt": ["flask==3.1.3", "ddgs>=9.16.0"]},
        "pyproject": ["Flask==3.1.3", "pillow>=13.0.0"],
        "locked": {
            "flask": frozenset({"3.1.3"}),
            "pillow": frozenset({"13.0.0"}),
            "ddgs": frozenset({"9.16.0"}),
        },
        "lock_requires": {
            "flask": hygiene_deps.requirement_shape("flask", "==3.1.3", [])[1],
            "pillow": hygiene_deps.requirement_shape("pillow", ">=13.0.0", [])[1],
        },
    }
    base.update(overrides)
    return hygiene_deps.PythonManifests(**base)


def test_a_range_in_a_requirements_file_is_unpinned_but_a_locked_pyproject_range_is_not():
    assert hygiene_deps.unpinned_requirements(_manifests()) == [
        "requirements.txt: ddgs>=9.16.0 is a range (uv.lock resolves 9.16.0)"
    ]
    unlocked = _manifests(locked={"flask": frozenset({"3.1.3"})})
    assert "pyproject.toml: pillow>=13.0.0 is a range and uv.lock does not lock it" in (
        hygiene_deps.unpinned_requirements(unlocked)
    )


def test_pins_that_disagree_between_files_or_with_the_lock_are_named():
    assert hygiene_deps.pin_disagreements(_manifests()) == []
    split = _manifests(requirement_files={"requirements.txt": ["flask==3.1.2"]})
    found = hygiene_deps.pin_disagreements(split)
    assert any(
        "flask is pinned to 3.1.3 in pyproject.toml, 3.1.2 in requirements.txt" in item
        for item in found
    )
    assert any("uv.lock resolves 3.1.3" in item for item in found)


def test_a_lock_resolved_for_another_pyproject_is_stale():
    stale = _manifests(
        pyproject=["Flask==3.1.4", "pillow>=13.0.0"], locked={"flask": frozenset({"3.1.4"})}
    )
    found = hygiene_deps.stale_lock(stale)
    assert len(found) == 1 and "flask" in found[0]
    assert hygiene_deps.stale_lock(_manifests(lock_requires=None)) != []


def test_exact_pin():
    assert hygiene_deps.exact_pin("httpx[http2]==0.28.1") == ("httpx", "0.28.1")
    assert hygiene_deps.exact_pin("gunicorn>=25.0,<26") == ("gunicorn", None)
    assert hygiene_deps.exact_pin("numpy==2.*") == ("numpy", None)


@pytest.mark.parametrize(
    ("version", "spec", "expected"),
    [
        ("1.4.2", "^1.2.0", True),
        ("2.0.0", "^1.2.0", False),
        ("0.2.9", "^0.2.3", True),
        ("0.3.0", "^0.2.3", False),
        ("1.2.9", "~1.2.3", True),
        ("1.3.0", "~1.2.3", False),
        ("2.7.5", "2.7.5", True),
        ("2.7.6", "2.7.5", False),
        ("6.4.1", ">=6.4.1", True),
        ("4.2.0", "^3.0.0 || ^4.0.0", True),
        ("1.0.0", "file:..", None),
        ("1.0.0", "1.0.0 - 2.0.0", None),
    ],
)
def test_satisfies(version, spec, expected):
    assert hygiene_deps.satisfies(version, spec) is expected


def test_lock_misses():
    package = {"dependencies": {"react": "^19.2.8", "openalgo": "file:.."}}
    lock: dict[str, Any] = {
        "lockfileVersion": 3,
        "packages": {
            "": {"dependencies": {"react": "^19.2.8", "openalgo": "file:.."}},
            "node_modules/react": {"version": "19.2.9", "integrity": "sha512-x"},
            "node_modules/openalgo": {"resolved": "..", "link": True},
        },
    }
    assert hygiene_deps.lock_misses(package, lock, ["dependencies"]) == []
    lock["packages"]["node_modules/react"]["version"] = "20.0.0"
    assert hygiene_deps.lock_misses(package, lock, ["dependencies"]) == [
        "react: the lock holds 20.0.0, outside ^19.2.8"
    ]
    assert hygiene_deps.lock_misses(package, None, ["dependencies"])[0].startswith(
        "frontend/package-lock.json is missing"
    )
    drifted = {"dependencies": {"react": "^19.3.0", "openalgo": "file:.."}}
    assert any(
        "lock root records ^19.2.8" in item
        for item in hygiene_deps.lock_misses(drifted, lock, ["dependencies"])
    )


WORKFLOW_TEXT = """
jobs:
  scan:
    steps:
      - name: Bandit security scan
        run: |
          # bandit is tolerated so a formatter crash does not kill the run
          uv run bandit -r . \\
            -f json -o bandit.json || true
          if [ ! -s bandit.sarif ] || ! python -c 'import json; json.load(open("bandit.sarif"))'; then
            echo stub
          fi
      - name: pip-audit hard
        run: uv run pip-audit --strict
      - name: pip-audit soft
        run: uv run pip-audit
        continue-on-error: true
      - name: npm audit
        working-directory: frontend
        run: npm audit --omit=dev
      - name: Upload
        uses: actions/upload-artifact@v6
"""


def test_scan_steps_tell_a_swallowed_scanner_from_one_that_can_fail():
    import yaml

    steps = hygiene_deps.scan_steps(
        yaml.safe_load(WORKFLOW_TEXT), WORKFLOW_TEXT, "w.yml", DATA["workflows"]
    )
    verdicts = {step.name: step.can_fail for step in steps}
    assert verdicts == {
        "Bandit security scan": False,
        "pip-audit hard": True,
        "pip-audit soft": False,
        "npm audit": True,
    }
    assert steps[0].where == "w.yml:5"
    assert hygiene_deps.audited_ecosystems(steps, DATA["workflows"]["scanners"]) >= {
        "python",
        "npm",
    }


def test_commands_run_skips_wrappers_and_assignments():
    assert hygiene_deps.commands_run("FOO=1 uv run bandit -r . || true") == ["bandit -r", "true"]
    assert hygiene_deps.commands_run("python -m pip_audit --format json") == ["pip_audit --format"]
    assert hygiene_deps.commands_run("cd frontend && npm audit --json") == [
        "cd frontend",
        "npm audit",
    ]


AUTH_STORE = """
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface User {
  username: string
  sessionToken: string
}

interface AuthStore {
  user: User | null
  apiKey: string | null
  isAuthenticated: boolean
  setApiKey: (apiKey: string | null) => void
  logout: () => void
}

export const useAuthStore = create<AuthStore>()(
  persist(
    (set) => ({
      user: null,
      apiKey: null,
      isAuthenticated: false,
      setApiKey: (apiKey) => set({ apiKey }),
      logout: () => set({ user: null, apiKey: null }),
    }),
    {
      name: 'openalgo-auth',%s
    }
  )
)
"""


def _secrets(partialize: str = "") -> list[str]:
    stores = hygiene_sources.persisted_stores(AUTH_STORE % partialize, "authStore.ts")
    return hygiene_sources.secret_fields(stores, DATA["persist"]["sensitive"])


def test_a_store_persisted_whole_writes_its_api_key_and_nested_tokens():
    assert _secrets() == [
        "authStore.ts:19 store 'openalgo-auth' persists user.sessionToken to localStorage",
        "authStore.ts:19 store 'openalgo-auth' persists apiKey to localStorage",
    ]


def test_partialize_keeps_only_the_named_keys():
    kept = "\n      partialize: (state) => ({ isAuthenticated: state.isAuthenticated }),"
    assert _secrets(kept) == []
    dropped = "\n      partialize: (state) => ({ user: state.user, apiKey: undefined }),"
    assert _secrets(dropped) == [
        "authStore.ts:19 store 'openalgo-auth' persists user.sessionToken to localStorage"
    ]


def test_a_partialize_this_reader_cannot_follow_is_reported_unreadable():
    spread = "\n      partialize: (state) => ({ ...state, apiKey: undefined }),"
    stores = hygiene_sources.persisted_stores(AUTH_STORE % spread, "authStore.ts")
    assert [store.readable for store in stores] == [False]


def test_a_file_without_the_zustand_persist_import_is_not_a_store():
    assert hygiene_sources.persisted_stores("function persist(x) {}\npersist(1)", "panel.tsx") == []


def test_csrf_switch_misses():
    words = DATA["csrf"]
    probe = {"CSRF_ENABLED": "FALSE", "CSRF_TIME_LIMIT": "-60"}
    silent = {"warnings": [], "config": {"WTF_CSRF_ENABLED": False, "WTF_CSRF_TIME_LIMIT": -60}}
    assert len(hygiene_headers.csrf_switch_misses(silent, probe, words)) == 2
    warned = {
        "warnings": [
            "WARNING app: CSRF protection is disabled (CSRF_ENABLED=FALSE)",
            "WARNING app: CSRF_TIME_LIMIT=-60 is out of range; using 3600",
        ],
        "config": {"WTF_CSRF_ENABLED": False, "WTF_CSRF_TIME_LIMIT": -60},
    }
    assert hygiene_headers.csrf_switch_misses(warned, probe, words) == []
    clamped = {"warnings": [], "config": {"WTF_CSRF_ENABLED": True, "WTF_CSRF_TIME_LIMIT": 3600}}
    assert hygiene_headers.csrf_switch_misses(clamped, probe, words) == []
    refused = {"error": "ValueError: CSRF_TIME_LIMIT must be positive"}
    assert "did not start" in hygiene_headers.csrf_switch_misses(refused, probe, words)[0]


def test_engineio_packets():
    assert hygiene_origins.engineio_sid('0{"sid":"abc","upgrades":[]}') == "abc"
    assert hygiene_origins.engineio_sid("44{}") == ""
    assert hygiene_origins.connect_accepted('40{"sid":"x"}', "/")
    assert not hygiene_origins.connect_accepted(
        '44{"message":"Connection rejected by server"}', "/"
    )
    market = '42/market,["connected",{}]\x1e40/market,{"sid":"y"}'
    assert hygiene_origins.connect_accepted(market, "/market")
    assert not hygiene_origins.connect_accepted(market, "/")
    assert hygiene_origins.connect_packet("/market") == "40/market,"


def _try(origin: str, session: bool, connected: bool) -> hygiene_origins.SocketTry:
    return hygiene_origins.SocketTry(origin, "/", session, origin, "true", connected, connected, "")


def test_socket_misses_count_foreign_and_sessionless_connections_and_flag_a_failed_control():
    own = "http://127.0.0.1:5000"
    tries = [
        _try(own, True, True),
        _try(own, False, False),
        _try("http://evil.example", True, True),
        _try("http://evil.example", False, False),
    ]
    misses, accepted = hygiene_origins.socket_misses(tries, own)
    assert accepted == 1 and "evil.example with the session cookie" in misses[0]
    misses, accepted = hygiene_origins.socket_misses(
        [_try(own, True, False), _try(own, False, True)], own
    )
    assert accepted == 1
    assert any(miss.startswith("control:") for miss in misses)


def test_audit_reports_are_counted():
    pip_report = {
        "dependencies": [
            {"name": "a", "version": "1", "vulns": [{"id": "GHSA-1", "fix_versions": ["2"]}]},
            {"name": "b", "version": "1", "vulns": []},
        ]
    }
    findings, affected = hygiene_deps.pip_audit_findings(pip_report)
    assert affected == 1 and findings == ["a 1: GHSA-1 (fixed in 2)"]
    npm_report = {
        "vulnerabilities": {"axios": {"severity": "high", "range": "<1.2"}},
        "metadata": {"vulnerabilities": {"high": 1, "total": 1}},
    }
    assert hygiene_deps.npm_audit_counts(npm_report) == {
        "critical": 0,
        "high": 1,
        "moderate": 0,
        "low": 0,
        "info": 0,
    }
    assert hygiene_deps.npm_audit_findings(npm_report) == ["axios high <1.2"]


def test_the_live_dependency_audit_is_skipped_without_the_live_switch(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(LIVE_GATE, raising=False)
    ctx = SuiteContext(
        suite="security-deps-live",
        area="security",
        tier="live",
        profile="ci",
        root=tmp_path / "root",
        evidence_dir=tmp_path / "report" / "evidence" / "security-deps-live",
    )
    result = hygiene_deps.run_deps_live(ctx)
    assert result.skipped and LIVE_GATE in result.skipped
    assert result.cases == []
    assert not (tmp_path / "root").exists()


def test_the_offline_dependency_and_source_cases_run_on_this_checkout(tmp_path: Path):
    ctx = SuiteContext(
        suite="security-hygiene",
        area="security",
        tier="hermetic",
        profile="ci",
        root=tmp_path / "root",
        evidence_dir=tmp_path / "report" / "evidence" / "security-hygiene",
    )
    children = hygiene_core.ChildQueue(tmp_path, [])
    run = hygiene_core.Run(ctx, world=None, data=DATA, wanted=set(), children=children)  # type: ignore[arg-type]
    found = [build(run) for _case_id, build in hygiene.STATIC_CASES]
    assert [case.id for case in found] == [case_id for case_id, _build in hygiene.STATIC_CASES]
    for case in found:
        assert case.measurements and all(item.unit == "count" for item in case.measurements)
        assert case.passed == (not case.misses)
        assert case.evidence_path and (tmp_path / "report" / case.evidence_path).exists()


def test_cors_targets_cover_every_api_and_cross_origin_rule_and_one_rule_per_blueprint():
    from flask import Blueprint, Flask
    from flask_cors import cross_origin

    app = Flask("cors-targets")
    pages = Blueprint("pages", __name__)
    pages.add_url_rule("/a", "a", lambda: "")
    pages.add_url_rule("/b", "b", lambda: "")
    pages.add_url_rule("/api/c", "c", lambda: "")
    tools = Blueprint("tools", __name__)
    tools.add_url_rule("/tools/d", "d", cross_origin()(lambda: ""))
    tools.add_url_rule("/tools/e", "e", lambda: "")
    app.register_blueprint(pages)
    app.register_blueprint(tools)
    app.add_url_rule("/own", "own", lambda: "")
    chosen = {rule.rule: direct for rule, direct in hygiene_origins.cross_origin_targets(app)}
    assert chosen == {"/a": False, "/api/c": True, "/own": False, "/tools/d": True}

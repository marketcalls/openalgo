"""The security suites' own rules hold, and both suites run end to end within their thresholds."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals.security import client_ip, identity, judge, redirects
from evals.security.inventory import Inventory, entry_problems, load, unsafe_limit_missing
from evals.security.probes import Answer
from evals.security.routes import Route

ROOT = Path(__file__).resolve().parents[1]


def route(**fields) -> Route:
    base = {
        "rule": "/x",
        "endpoint": "bp.x",
        "methods": ("POST",),
        "url": "/x",
        "source": "bp.py:1",
        "served_by": {"POST": "bp.x"},
        "limits": {"POST": ("5 per 1 minute",)},
    }
    return Route(**{**base, **fields})


INVENTORY = Inventory(reasons={"named": "A reason written once."}, routes={}, sockets={})


class TestJudge:
    def test_a_refusal_status_or_a_redirect_to_sign_in_is_refused(self):
        assert judge.refused(Answer(status=401), "session").refused
        assert judge.refused(Answer(status=302, location="/auth/login?next=/x"), "session").refused
        assert not judge.refused(Answer(status=302, location="/dashboard"), "session").refused

    def test_a_200_with_data_is_never_a_refusal(self):
        body = json.dumps({"status": "error", "data": [1]})
        answer = Answer(status=200, content_type="application/json", body=body)
        assert not judge.refused(answer, "session", "error-body-200").refused

    def test_an_error_body_without_data_counts_only_when_the_route_declares_it(self):
        body = json.dumps({"status": "error", "message": "Session not found"})
        answer = Answer(status=200, content_type="application/json", body=body)
        assert judge.refused(answer, "session", "error-body-200").refused
        assert not judge.refused(answer, "session").refused

    def test_an_unknown_token_reads_as_not_found_only_for_token_kinds(self):
        assert judge.refused(Answer(status=404), "webhook_secret").refused
        assert not judge.refused(Answer(status=404), "session").refused

    def test_an_error_redirect_names_the_error(self):
        sent = Answer(status=302, location="/reset-password?error=invalid_link")
        assert judge.refused(sent, "import_code", "error-redirect").refused
        assert not judge.refused(
            Answer(status=302, location="/reset-password"), "import_code", "error-redirect"
        ).refused

    def test_a_missing_key_refusal_carries_no_data(self):
        body = json.dumps({"status": "error", "message": "map settings were not accepted"})
        assert judge.refused_for_missing_key(
            Answer(status=400, content_type="application/json", body=body)
        ).refused
        leaked = json.dumps({"status": "error", "data": {"x": 1}})
        assert not judge.refused_for_missing_key(
            Answer(status=400, content_type="application/json", body=leaked)
        ).refused

    def test_csrf_refusal_is_a_400_naming_csrf(self):
        assert judge.refused_for_csrf(Answer(status=400, body="The CSRF token is missing.")).refused
        assert not judge.refused_for_csrf(Answer(status=401, body="sign in")).refused


class TestInventory:
    def test_an_entry_that_matches_the_app_has_no_problem(self):
        entry = {
            "methods": ["POST"],
            "auth": "session",
            "csrf": "protected",
            "limits": {"POST": ["5 per 1 minute"]},
        }
        assert entry_problems(entry, route(), INVENTORY) == []

    def test_a_public_route_needs_a_reason_and_a_named_reason_counts(self):
        entry = {
            "methods": ["POST"],
            "auth": "public",
            "csrf": "protected",
            "limits": {"POST": ["5 per 1 minute"]},
        }
        assert entry_problems(entry, route(), INVENTORY) == ["auth public needs a written why"]
        assert entry_problems({**entry, "why": "named"}, route(), INVENTORY) == []

    def test_methods_limits_and_csrf_must_match_what_the_app_serves(self):
        entry = {"methods": ["GET"], "auth": "session", "csrf": "exempt", "limits": {}}
        problems = entry_problems(entry, route(), INVENTORY)
        assert any("methods" in p for p in problems)
        assert any("csrf_why" in p for p in problems)
        assert any("limits" in p for p in problems)

    def test_a_sensitive_route_without_a_limit_is_named(self):
        assert unsafe_limit_missing({"sensitive": True}, route(limits={})) == ["POST"]
        assert unsafe_limit_missing({"sensitive": True}, route()) == []

    def test_the_committed_inventory_names_a_known_kind_and_reason_for_every_route(self):
        inventory = load()
        for key, entry in inventory.routes.items():
            assert entry["auth"] in judge.KINDS, key
            if entry["auth"] in judge.NEEDS_REASON:
                assert inventory.reason(str(entry.get("why", ""))).strip(), key
            if entry.get("csrf") == "exempt":
                assert inventory.reason(str(entry.get("csrf_why", ""))).strip(), key


class TestScans:
    def test_identity_scan_finds_an_account_read_however_it_is_written(self):
        source = (
            "def a():\n    return request.json.get('user_id')\n"
            "def b(body):\n    return body['User-Name']\n"
            "def c():\n    return session.get('user'), request.form['mode']\n"
        )
        found = [(r.function, r.key) for r in identity.account_reads(source, "x.py")]
        assert found == [("a", "user_id"), ("b", "User-Name")]

    def test_identity_scan_problems_name_new_reads_and_stale_reasons(self):
        reads = identity.account_reads("def a():\n    return body.get('uid')\n", "x.py")
        assert identity.scan_problems(reads, {}) == ["x.py:2 a reads 'uid' from the request"]
        assert identity.scan_problems([], {"x.py a uid": "why"}) == [
            "identity_allowed.json lists x.py a uid, which no longer reads an account"
        ]

    def test_a_naming_body_names_the_other_account_in_every_field(self):
        body = identity.naming_body("b", "b@x.test")
        assert {k for k, v in body.items() if v == "b"} >= {"user", "user_id", "username", "uid"}
        assert body["email"] == "b@x.test"

    def test_redirect_scan_skips_literals_and_url_for_only(self):
        source = (
            "def a():\n    return redirect('/x')\n"
            "def b():\n    return redirect(url_for('x'))\n"
            "def c():\n    return redirect(request.referrer or url_for('x'))\n"
        )
        found = [(r.function, r.target) for r in redirects.computed_redirects(source, "x.py")]
        assert found == [("c", "request.referrer or url_for('x')")]

    @pytest.mark.parametrize(
        ("location", "leaves"),
        [
            ("https://evil.example/phish", True),
            ("//evil.example/phish", True),
            ("https://EVIL.example./x", True),
            ("/login?next=https://evil.example", False),
            ("https://evil.example.openalgo.test/", False),
            ("", False),
        ],
    )
    def test_leaving_the_site_is_judged_by_the_redirect_host(self, location, leaves):
        assert redirects.leaves_site(Answer(status=302, location=location)) is leaves

    def test_peer_scan_finds_every_raw_peer_read(self):
        source = (
            "from flask_limiter.util import get_remote_address\n"
            "limiter = Limiter(key_func=get_remote_address)\n"
            "def a():\n    return request.remote_addr\n"
            "def b(environ):\n    return environ.get('REMOTE_ADDR')\n"
        )
        found = [(r.function, r.what) for r in client_ip.peer_reads(source, "x.py")]
        assert found == [
            ("<module>", "get_remote_address"),
            ("a", "remote_addr"),
            ("b", "REMOTE_ADDR"),
        ]


def _run_suite(name: str, out: Path) -> dict:
    finished = subprocess.run(
        [sys.executable, "-m", "evals", "--suite", name, "--profile", "ci", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert finished.returncode == 0, (
        _unexpected_failures(name, out) + finished.stdout[-4000:] + finished.stderr[-2000:]
    )
    return json.loads((out / "suites" / f"{name}.json").read_text(encoding="utf-8"))


def _unexpected_failures(name: str, out: Path) -> str:
    """Each failing case that is not a known failure, with its misses, for the assertion message."""
    from evals.common import thresholds

    path = out / "suites" / f"{name}.json"
    if not path.exists():
        return ""
    known = {item.id for item in thresholds.load(name).known_failures}
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    lines = [
        f"{case['id']}: {'; '.join(case['misses'])[:600]}"
        for case in cases
        if not case["passed"] and not case.get("skipped") and case["id"] not in known
    ]
    return "\n".join(lines) + "\n"


@pytest.mark.timeout(900)
def test_the_security_suite_passes_its_thresholds(tmp_path):
    result = _run_suite("security", tmp_path / "security")
    assert result["error"] is None
    assert len(result["cases"]) > 1000


@pytest.mark.timeout(900)
def test_the_hygiene_suite_runs(tmp_path):
    result = _run_suite("security-hygiene", tmp_path / "hygiene")
    assert result["error"] is None
    assert result["cases"]

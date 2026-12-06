"""Redirect helpers must keep error-path navigation on this application.

An attacker-controlled ``Referer`` header must not be able to turn the CSRF or
rate-limit error path into an open redirect to an external site.

Offline: no server, no database, no broker.
"""

import pytest
from flask import Flask

from utils.redirects import is_local_url, safe_redirect_target

HOST = "localhost:5000"


@pytest.fixture
def app_ctx():
    app = Flask(__name__)
    with app.test_request_context("/", base_url=f"http://{HOST}"):
        yield


@pytest.mark.parametrize(
    "target",
    [
        "/admin",
        "/admin/logs?page=2",
        "admin",
        "admin/logs",
        f"http://{HOST}/admin",
        f"https://{HOST}/admin",
    ],
)
def test_local_targets_accepted(app_ctx, target):
    assert is_local_url(target) is True


@pytest.mark.parametrize(
    "target",
    [
        "http://evil.example/admin",
        "https://evil.example",
        "//evil.example/admin",  # scheme-relative
        "/\\evil.example/admin",  # backslash variant browsers normalise to //
        "\\\\evil.example",
        "javascript:alert(document.cookie)",
        "data:text/html,<script>alert(1)</script>",
        "http://localhost:5000@evil.example/",  # userinfo trick
        "",
        None,
        "   ",
        "/admin\r\nLocation: http://evil.example",
    ],
)
def test_external_or_malformed_rejected(app_ctx, target):
    assert is_local_url(target) is False


def test_fallback_used_when_target_is_external(app_ctx):
    assert safe_redirect_target("http://evil.example", "/auth/login") == "/auth/login"


def test_fallback_used_when_target_missing(app_ctx):
    assert safe_redirect_target(None, "/auth/login") == "/auth/login"


def test_target_kept_when_local(app_ctx):
    assert safe_redirect_target("/admin/logs", "/auth/login") == "/admin/logs"


# ---------------------------------------------------------------------------
# Parser edge cases and the handler wiring itself.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target",
    [
        "\\//evil.example/admin",  # backslash then network-path
        "\\\\evil.example",
        "/\\/evil.example",
        "http://[",  # urlparse raises ValueError
        "http://[::1",  # unterminated IPv6 literal
    ],
)
def test_parser_hostile_targets_rejected_without_raising(app_ctx, target):
    assert is_local_url(target) is False


def test_blank_target_does_not_become_relative():
    app = Flask(__name__)
    with app.test_request_context("/", base_url=f"http://{HOST}"):
        assert is_local_url("   ") is False


def test_admin_ratelimit_handler_does_not_redirect_offsite():
    """The 429 handler must not turn an external Referer into a redirect target."""
    from blueprints import admin as admin_module

    app = Flask(__name__)
    app.secret_key = "test-secret"  # flash() needs a session
    with app.test_request_context("/admin/x", headers={"Referer": "http://evil.example/p"}):
        response = admin_module.ratelimit_handler(Exception("429"))
    location = response.headers.get("Location", "")
    assert "evil.example" not in location
    assert location.endswith("/admin")

"""Device sign-in pages: /device and /devices are known routes that cannot be framed.

A signed-out phone opening a device's approval link must get the page, not a
404 counted toward its IP ban. Both pages carry their own Content-Security-
Policy with ``frame-ancestors 'none'`` and ``X-Frame-Options: DENY``, so their
protection against framing does not rest on ``CSP_FRAME_ANCESTORS`` (M-1);
every other page keeps the global policy.

The signed-out ``/auth/session-status`` answer says whether the session cookie
is HTTPS-only, so the approval page opened over plain http on an https install
can say to use the domain instead of looping on the login page.

Design: docs/prd/device-auth.md, "Approval page" and "Device-facing links".
"""

import pytest
from flask import Flask

import blueprints.auth as auth_bp_module
from blueprints import react_app
from csp import apply_csp_middleware

PAGES = ["/device", "/devices"]
INDEX = "<!doctype html><html><head></head><body><div id=root></div></body></html>"


@pytest.fixture
def dist(tmp_path, monkeypatch):
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    monkeypatch.setattr(react_app, "FRONTEND_DIST", root)
    return root


@pytest.fixture(autouse=True)
def csp_env(monkeypatch):
    for key in ("CSP_ENABLED", "CSP_REPORT_ONLY", "CSP_FRAME_ANCESTORS", "CSP_DEFAULT_SRC"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CSP_FRAME_ANCESTORS", "'self'")


def _client():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(react_app.react_bp)
    apply_csp_middleware(app)
    return app.test_client()


def _directives(header):
    return dict(
        (part.strip().split(" ", 1) + [""])[:2] for part in header.split(";") if part.strip()
    )


@pytest.mark.parametrize("path", PAGES)
def test_a_signed_out_visit_gets_the_page(dist, path):
    response = _client().get(path)
    assert response.status_code == 200
    assert response.mimetype == "text/html"
    assert "id=root" in response.get_data(as_text=True)


@pytest.mark.parametrize("path", [p + "/" for p in PAGES])
def test_a_trailing_slash_is_the_same_page(dist, path):
    assert _client().get(path).status_code == 200


@pytest.mark.parametrize("path", PAGES)
def test_the_page_cannot_be_framed_whatever_csp_frame_ancestors_says(dist, path):
    client = _client()
    response = client.get(path)
    policy = _directives(response.headers["Content-Security-Policy"])
    assert policy["frame-ancestors"] == "'none'"
    assert response.headers["X-Frame-Options"] == "DENY"

    # The global directives are otherwise unchanged.
    login = _directives(client.get("/login").headers["Content-Security-Policy"])
    assert login["frame-ancestors"] == "'self'"
    assert {k: v for k, v in policy.items() if k != "frame-ancestors"} == {
        k: v for k, v in login.items() if k != "frame-ancestors"
    }


@pytest.mark.parametrize("path", PAGES)
def test_other_pages_keep_the_global_policy(dist, path):
    client = _client()
    client.get(path)
    for other in ("/login", "/"):
        policy = _directives(client.get(other).headers["Content-Security-Policy"])
        assert policy["frame-ancestors"] == "'self'"


@pytest.mark.parametrize("path", PAGES)
def test_with_csp_switched_off_the_page_still_cannot_be_framed(dist, path, monkeypatch):
    monkeypatch.setenv("CSP_ENABLED", "FALSE")
    response = _client().get(path)
    assert response.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    assert response.headers["X-Frame-Options"] == "DENY"


@pytest.mark.parametrize("path", PAGES)
def test_in_report_only_mode_framing_is_still_enforced(dist, path, monkeypatch):
    monkeypatch.setenv("CSP_REPORT_ONLY", "TRUE")
    response = _client().get(path)
    # Enforced: only the framing rule, so an operator testing a policy in
    # report-only mode does not have it enforced on these two pages.
    assert response.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    report_only = _directives(response.headers["Content-Security-Policy-Report-Only"])
    assert report_only["frame-ancestors"] == "'self'"


@pytest.mark.parametrize("path", PAGES)
def test_an_unbuilt_frontend_still_answers_unframed(tmp_path, monkeypatch, path):
    monkeypatch.setattr(react_app, "FRONTEND_DIST", tmp_path / "missing")
    response = _client().get(path)
    assert response.status_code == 503
    assert _directives(response.headers["Content-Security-Policy"])["frame-ancestors"] == "'none'"
    assert response.headers["X-Frame-Options"] == "DENY"


# --- the signed-out session status says whether the cookie needs https ----------------------


@pytest.mark.parametrize("secure", [True, False])
def test_the_signed_out_session_status_says_whether_the_cookie_needs_https(secure):
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.config["SESSION_COOKIE_SECURE"] = secure
    with app.test_request_context("/auth/session-status"):
        body = auth_bp_module.get_session_status()[0].get_json()
    assert body["authenticated"] is False
    assert body["session_needs_https"] is secure

"""Noren OAuth logins (TradeSmart, Zebu) take their inputs safely.

- TradeSmart's manual fallback takes a ready access token only from a form
  POST. A token in the query string lands in browser history, proxy and access
  logs and Referer headers, so a GET carrying one is not a login.
- Zebu with a BROKER_API_KEY that is unset or not userid:::client_id answers
  with a readable login failure instead of raising out of the callback.

The login slot, the pending-login check and the commit are replaced; nothing
reaches a broker or the network.
"""

import inspect
from types import SimpleNamespace

import pytest
from flask import Flask, session

from blueprints import brlogin
from broker.zebu.api import auth_api as zebu_auth

TOKEN = "SENTINEL_ACCESS_TOKEN_5d1c"


class CallbackApp(Flask):
    """The app attribute the callback reads its broker's auth function from."""

    broker_auth_functions: dict = {}


@pytest.fixture
def callback(monkeypatch):
    """Run the broker callback and record what it would store."""
    keys = SimpleNamespace(api_key="CLIENT:::APPKEY", api_secret="", redirect_url="")
    monkeypatch.setattr(brlogin, "begin_broker_login", lambda *args, **kwargs: keys)
    monkeypatch.setattr(brlogin, "has_pending_login", lambda *args, **kwargs: True)
    monkeypatch.setattr(brlogin, "_claim_login", lambda broker: None)
    stored = []

    def complete(auth_token, username, broker, **kwargs):
        stored.append(auth_token)
        return "stored"

    monkeypatch.setattr(brlogin, "_complete_login", complete)
    failures = []

    def fail(message, forward_url="broker.html"):
        failures.append(message)
        return "failed"

    monkeypatch.setattr(brlogin, "handle_auth_failure", fail)

    def run(broker, path, method="GET", form=None, auth=None):
        app = CallbackApp(__name__)
        app.secret_key = "test-only"
        app.config["WTF_CSRF_ENABLED"] = False
        app.broker_auth_functions = {f"{broker}_auth": auth or (lambda *args: (None, "refused"))}
        with app.test_request_context(path, method=method, data=form):
            session["user"] = "alice"
            response = inspect.unwrap(brlogin.broker_callback)(broker)
        return SimpleNamespace(response=response, stored=stored, failures=failures)

    return run


def test_tradesmart_ignores_an_access_token_in_the_query_string(callback, monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "CLIENT:::APPKEY")

    result = callback("tradesmart", f"/tradesmart/callback?access_token={TOKEN}&uid=CLIENT")

    assert result.stored == []
    assert result.response.status_code == 302
    assert TOKEN not in result.response.headers["Location"]


def test_tradesmart_accepts_an_access_token_posted_from_a_form(callback):
    result = callback(
        "tradesmart",
        "/tradesmart/callback",
        method="POST",
        form={"access_token": TOKEN, "uid": "CLIENT"},
    )

    assert result.stored == [f"CLIENT:::{TOKEN}"]


def test_tradesmart_oauth_code_still_completes_the_login(callback):
    result = callback(
        "tradesmart", "/tradesmart/callback?code=abc", auth=lambda code: ("CLIENT:::minted", None)
    )

    assert result.stored == ["CLIENT:::minted"]


def _no_network():
    raise AssertionError("the token exchange must not reach Zebu with a malformed key")


@pytest.mark.parametrize("api_key", [None, "", "Z56004", "Z56004:::"])
def test_zebu_token_exchange_reports_a_malformed_key(monkeypatch, api_key):
    monkeypatch.setattr(zebu_auth, "get_httpx_client", _no_network)
    if api_key is None:
        monkeypatch.delenv("BROKER_API_KEY", raising=False)
    else:
        monkeypatch.setenv("BROKER_API_KEY", api_key)

    auth_token, error = zebu_auth.authenticate_broker("code")

    assert auth_token is None
    assert "userid:::client_id" in error


@pytest.mark.parametrize("api_key", ["Z56004", "Z56004:::"])
def test_zebu_sign_in_reports_a_malformed_key(callback, monkeypatch, api_key):
    monkeypatch.setenv("BROKER_API_KEY", api_key)

    result = callback("zebu", "/zebu/callback")

    assert result.response == "failed"
    assert "userid:::client_id" in result.failures[-1]


def test_zebu_sign_in_redirects_with_the_client_id(callback, monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "Z56004:::Z56004_U")

    result = callback("zebu", "/zebu/callback")

    assert result.response.status_code == 302
    assert result.response.headers["Location"].endswith("client_id=Z56004_U")

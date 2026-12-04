"""The analyzer toggle API honours Semi-Auto order mode (#2520).

toggle_analyzer_mode() must refuse /api/v1/analyzer/toggle with 403 when the
key's owner is in Semi-Auto mode. get_order_mode() is keyed by user id, so the
service has to resolve the API key to its user first. It used to pass the raw
API key, which never matched a row and always read "auto", so the 403 was
never returned.
"""

import pytest

import database.auth_db as auth_db
import services.analyzer_service as analyzer_service

API_KEY = "a" * 64
USER_ID = "trader"


class _ImmediateExecutor:
    """Stands in for the API log executor so nothing runs on a pool thread."""

    def __init__(self):
        self.calls = []

    def submit(self, fn, *args, **kwargs):
        self.calls.append((fn, args, kwargs))


@pytest.fixture
def toggle(monkeypatch):
    """Wire toggle_analyzer_mode to fakes and return a recorder of what ran."""
    state = {"order_mode": "semi_auto", "user_id": USER_ID, "toggled": [], "lookups": []}

    monkeypatch.setattr(analyzer_service, "get_auth_token_broker", lambda key: ("token", "zerodha"))

    def fake_verify_api_key(key):
        return state["user_id"] if key == API_KEY else None

    def fake_get_order_mode(user_id):
        # Mirrors the real lookup: ApiKeys filtered by user_id, "auto" when
        # nothing matches.
        state["lookups"].append(user_id)
        return state["order_mode"] if user_id == USER_ID else "auto"

    monkeypatch.setattr(auth_db, "verify_api_key", fake_verify_api_key)
    monkeypatch.setattr(auth_db, "get_order_mode", fake_get_order_mode)

    def fake_with_auth(data, auth_token, broker, original_data):
        state["toggled"].append(data.get("mode"))
        return True, {"status": "success"}, 200

    monkeypatch.setattr(analyzer_service, "toggle_analyzer_mode_with_auth", fake_with_auth)
    monkeypatch.setattr(analyzer_service, "log_executor", _ImmediateExecutor())
    return state


def test_semi_auto_refuses_the_api_toggle(toggle):
    ok, body, status = analyzer_service.toggle_analyzer_mode({"mode": True}, api_key=API_KEY)

    assert status == 403
    assert ok is False
    assert "Semi-Auto" in body["message"]
    assert toggle["toggled"] == []
    # The order mode is read for the key's owner, never for the key itself.
    assert toggle["lookups"] == [USER_ID]


def test_auto_mode_still_toggles(toggle):
    toggle["order_mode"] = "auto"

    ok, body, status = analyzer_service.toggle_analyzer_mode({"mode": True}, api_key=API_KEY)

    assert (ok, status) == (True, 200)
    assert toggle["toggled"] == [True]


def test_a_key_that_resolves_to_no_user_is_refused(toggle):
    # The broker token lookup succeeded but the key no longer verifies (for
    # example it was regenerated in between). Refuse rather than fall back to
    # "auto" and let the toggle through.
    toggle["user_id"] = None

    ok, body, status = analyzer_service.toggle_analyzer_mode({"mode": True}, api_key=API_KEY)

    assert (ok, status) == (False, 403)
    assert body["message"] == "Invalid openalgo apikey"
    assert toggle["toggled"] == []
    assert toggle["lookups"] == []


def test_internal_calls_skip_the_order_mode_check(toggle):
    # The UI path passes auth_token and broker directly; the client may always
    # switch modes there, whatever the order mode.
    ok, _, status = analyzer_service.toggle_analyzer_mode(
        {"mode": True}, auth_token="token", broker="zerodha"
    )

    assert (ok, status) == (True, 200)
    assert toggle["lookups"] == []

"""ICICI Direct request signing, the bodies sent, and the login's session exchange."""

import base64
import hashlib
import re

import httpx
import pytest

from broker.icicidirect.api import auth_api, baseurl
from broker.icicidirect.api.errors import (
    KEYS_MISSING,
    SESSION_ENDED,
    SESSION_NOT_STARTED,
    SESSION_UNREADABLE,
    BreezeError,
)

APP_KEY = "app-key-123"
SECRET = "secret-xyz"
TIMESTAMP_FORM = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000Z$")


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    monkeypatch.setenv("BROKER_API_SECRET", SECRET)
    monkeypatch.setattr(baseurl, "acquire_slot", lambda kind="data": None)


def _capturing_client(monkeypatch, reply: dict, status: int = 200) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=reply)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(baseurl, "get_httpx_client", lambda: client)
    return seen


def test_checksum_is_sha256_of_timestamp_body_and_secret_key():
    expected = hashlib.sha256(
        ("2025-02-05T03:45:00.000Z" + '{"a":1}' + SECRET).encode()
    ).hexdigest()
    assert baseurl.checksum("2025-02-05T03:45:00.000Z", '{"a":1}', SECRET) == expected


def test_timestamp_is_utc_in_breeze_form():
    from datetime import UTC, datetime

    stamp = baseurl.utc_timestamp(datetime(2025, 2, 5, 9, 15, tzinfo=UTC))
    assert stamp == "2025-02-05T09:15:00.000Z"
    assert TIMESTAMP_FORM.match(baseurl.utc_timestamp())


def test_get_sends_the_body_it_signed(keys, monkeypatch):
    seen = _capturing_client(monkeypatch, {"Status": 200, "Error": None, "Success": {}})
    baseurl.signed_request("GET", "funds", "session-token", {})

    request = seen[0]
    body = request.content.decode("utf-8")
    assert body == "{}"
    stamp = request.headers["X-Timestamp"]
    assert (
        request.headers["X-Checksum"]
        == "token " + hashlib.sha256((stamp + body + SECRET).encode()).hexdigest()
    )
    assert request.headers["X-AppKey"] == APP_KEY
    assert request.headers["X-SessionToken"] == "session-token"


def test_delete_sends_its_body_so_the_signature_matches(keys, monkeypatch):
    seen = _capturing_client(
        monkeypatch, {"Status": 200, "Error": None, "Success": {"order_id": "1"}}
    )
    body = {"order_id": "1", "exchange_code": "NFO"}
    baseurl.signed_request("DELETE", "order", "session-token", body, kind="order")

    request = seen[0]
    sent = request.content.decode("utf-8")
    assert sent == '{"order_id":"1","exchange_code":"NFO"}'
    stamp = request.headers["X-Timestamp"]
    assert (
        request.headers["X-Checksum"]
        == "token " + hashlib.sha256((stamp + sent + SECRET).encode()).hexdigest()
    )


def test_missing_keys_refuse_before_any_request(monkeypatch):
    monkeypatch.delenv("BROKER_API_KEY", raising=False)
    monkeypatch.delenv("BROKER_API_SECRET", raising=False)
    seen = _capturing_client(monkeypatch, {"Status": 200, "Error": None, "Success": {}})
    with pytest.raises(BreezeError) as refused:
        baseurl.signed_request("GET", "funds", "token", {})
    assert str(refused.value) == KEYS_MISSING
    assert seen == []


def test_invalid_session_reply_is_the_session_ended_sentence(keys, monkeypatch):
    _capturing_client(monkeypatch, {"Status": 500, "Error": "Invalid session.", "Success": None})
    with pytest.raises(BreezeError) as refused:
        baseurl.signed_request("GET", "funds", "token", {})
    assert str(refused.value) == SESSION_ENDED


def test_static_ip_refusal_names_the_registration_action(keys, monkeypatch):
    _capturing_client(
        monkeypatch,
        {"Status": 500, "Error": "Request is not from a registered static IP.", "Success": None},
    )
    with pytest.raises(BreezeError) as refused:
        baseurl.signed_request("POST", "order", "token", {}, kind="order")
    assert "static IP" in str(refused.value)
    assert "Register this server's IP" in str(refused.value)


def test_a_failure_status_with_a_json_body_is_a_failed_read_not_an_empty_book(keys, monkeypatch):
    # A bare JSON error page has no Success field; read as an empty book it would
    # make an open position look flat, so the status decides before the body does.
    _capturing_client(monkeypatch, {"message": "Internal Server Error"}, status=500)
    with pytest.raises(BreezeError):
        baseurl.signed_request("GET", "portfoliopositions", "token", {})


def test_a_success_reply_without_a_success_field_is_refused(keys, monkeypatch):
    _capturing_client(monkeypatch, {"Status": 200, "Error": None})
    with pytest.raises(BreezeError):
        baseurl.signed_request("GET", "portfoliopositions", "token", {})


def test_a_null_success_field_is_the_broker_empty_book(keys, monkeypatch):
    _capturing_client(monkeypatch, {"Status": 200, "Error": None, "Success": None})
    reply = baseurl.signed_request("GET", "portfoliopositions", "token", {})
    assert reply["Success"] is None


def test_a_reply_that_is_not_json_is_refused(keys, monkeypatch):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    )
    monkeypatch.setattr(baseurl, "get_httpx_client", lambda: client)
    with pytest.raises(BreezeError):
        baseurl.signed_request("GET", "funds", "token", {})


def _session_for(user: str, key: str) -> str:
    return base64.b64encode(f"{user}:{key}".encode()).decode("ascii")


def test_login_stores_the_session_token_when_it_decodes_to_user_and_key(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    token = _session_for("user9", "sessionkey")
    monkeypatch.setattr(
        auth_api,
        "customer_details",
        lambda api_session, app_key: {"Success": {"session_token": token}},
    )
    assert auth_api.authenticate_broker("apisession-from-callback") == (token, None)


def test_login_refuses_an_answer_without_a_session_token(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    monkeypatch.setattr(auth_api, "customer_details", lambda api_session, app_key: {"Success": {}})
    assert auth_api.authenticate_broker("apisession") == (None, SESSION_UNREADABLE)


def test_login_refuses_a_token_that_is_not_user_and_key(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    not_a_pair = base64.b64encode(b"no-separator-here").decode("ascii")
    monkeypatch.setattr(
        auth_api,
        "customer_details",
        lambda api_session, app_key: {"Success": {"session_token": not_a_pair}},
    )
    assert auth_api.authenticate_broker("apisession") == (None, SESSION_UNREADABLE)


def test_login_without_a_callback_answer_starts_nothing(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    assert auth_api.authenticate_broker("") == (None, SESSION_NOT_STARTED)


def test_login_failure_never_puts_the_secret_in_the_sentence(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", APP_KEY)
    monkeypatch.setenv("BROKER_API_SECRET", SECRET)

    def refused(api_session: str, app_key: str) -> dict:
        raise BreezeError(SESSION_ENDED)

    monkeypatch.setattr(auth_api, "customer_details", refused)
    _, message = auth_api.authenticate_broker("apisession")
    assert message is not None
    assert SECRET not in message
    assert APP_KEY not in message

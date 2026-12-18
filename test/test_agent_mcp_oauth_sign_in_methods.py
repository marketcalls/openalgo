"""Two more ways a connector gets OAuth access: OpenAlgo's published client, and Auto-connect.

Offline, as ``test_agent_mcp_oauth.py``: a fake MCP server with its own
authorization server on 127.0.0.1, and the sign-in in a scratch SQLite file.

What is pinned, and why:

* **OpenAlgo's client (CIMD)** signs in with the address of its client ID
  metadata document as the client ID: nothing is registered, no secret
  exists, and a server that does not say it reads such documents is refused.
  The document names only OpenAlgo, its callback and the public client
  method, and is served only at a public https address.
* **Auto-connect** gets access with the trader's client ID and secret
  (RFC 6749 section 4.4): nothing is saved until the caller saves it, no
  refresh token is kept, it is fetched again the same way when it expires,
  and a refusal ends it until the trader reconnects.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from services.agent.mcp import oauth, oauth_discovery, oauth_store
from services.agent.mcp.oauth import CALLBACK_PATH, OwnClient, SignInError, SignInNeeded

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fakes = _load("fake_oauth_server", ROOT / "test" / "fixtures" / "mcp" / "fake_oauth_server.py")
harness = _load("oauth_harness", ROOT / "test" / "fixtures" / "mcp" / "oauth_harness.py")

KEY = harness.KEY
ALICE = "owner-alice-0123456789"
PUBLIC = "https://algo.example.com"
DOCUMENT = f"{PUBLIC}{oauth.CLIENT_DOCUMENT_PATH}"
CLIENT_ID = "traders-machine-client"
CLIENT_SECRET = "traders-Machine-Secret-5521"


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


@pytest.fixture
def clock(monkeypatch) -> Clock:
    import time

    fake = Clock(time.time())
    monkeypatch.setattr(oauth, "_now", fake)
    return fake


def finish(owner: str | None, location: str) -> tuple[int, str]:
    args = harness.query_of(location)
    returned = oauth.callback(owner, args)
    if returned.flow_id:
        return oauth.confirm(owner, returned.flow_id)
    return returned.status, returned.text


def params_of(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


def machine(server: Any) -> OwnClient:
    server.add_client(CLIENT_ID, "", CLIENT_SECRET)
    return OwnClient(id=CLIENT_ID, secret=CLIENT_SECRET)


def connected(server: Any) -> oauth.ClientAccess:
    access = oauth.fetch_client_access(server.url, machine(server))
    oauth.save_client_access(KEY, access)
    return access


# ---------------------------------------------------------------------------
# OpenAlgo's client (CIMD)
# ---------------------------------------------------------------------------


class TestOpenAlgosPublishedClient:
    def test_the_document_names_openalgo_its_callback_and_no_secret(self) -> None:
        document = oauth.client_document(PUBLIC)
        assert document == {
            "client_id": DOCUMENT,
            "client_name": "OpenAlgo",
            "client_uri": PUBLIC,
            "redirect_uris": [f"{PUBLIC}{CALLBACK_PATH}"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        assert "secret" not in json.dumps(document)

    def test_signs_in_with_the_document_address_and_registers_nothing(self, db, clock) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True, expires_in=60) as server:
            harness.add_connector(server.url)
            server.add_client(DOCUMENT, f"{PUBLIC}{CALLBACK_PATH}")
            started = oauth.start(
                KEY, server.url, owner=ALICE, origin=PUBLIC, client_document=DOCUMENT
            )
            params = params_of(started["authorization_url"])
            assert params["client_id"] == DOCUMENT
            assert params["redirect_uri"] == f"{PUBLIC}{CALLBACK_PATH}"
            assert params["code_challenge_method"] == "S256"

            location = server.authorize(started["authorization_url"])
            assert finish(ALICE, location) == (200, oauth.SIGNED_IN_PAGE)
            assert server.counts["register"] == 0
            record = oauth_store.load(KEY, server.url)
            assert record is not None and record.metadata_document is True
            assert record.client_id == DOCUMENT and record.client_secret is None
            assert server.client_auths == ["none"]

            renewed = oauth.access_token(KEY, server.url)
            assert renewed in server.live_access_tokens()
            assert server.counts["refresh"] == 1

    def test_a_server_that_reads_no_documents_is_refused(self, db) -> None:
        with fakes.FakeOAuthServer() as server:
            harness.add_connector(server.url)
            with pytest.raises(SignInError) as refused:
                oauth.start(KEY, server.url, owner=ALICE, origin=PUBLIC, client_document=DOCUMENT)
            assert str(refused.value) == oauth.NO_CLIENT_DOCUMENT
            assert server.counts["register"] == 0

    def test_signing_out_and_waiting_for_a_sign_in_keep_the_choice(self, db) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as server:
            harness.add_connector(server.url)
            oauth.require_sign_in(KEY, server.url, client_document=True)
            assert oauth.reuses_client_document(KEY, server.url) is True

            server.add_client(DOCUMENT, f"{PUBLIC}{CALLBACK_PATH}")
            started = oauth.start(
                KEY, server.url, owner=ALICE, origin=PUBLIC, client_document=DOCUMENT
            )
            finish(ALICE, server.authorize(started["authorization_url"]))
            oauth.sign_out(KEY, server.url)
            assert oauth.reuses_client_document(KEY, server.url) is True
            record = oauth_store.load(KEY, server.url)
            assert record is not None and record.tokens is None

    def test_choosing_your_own_client_drops_the_published_one(self, db) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as server:
            harness.add_connector(server.url)
            oauth.require_sign_in(KEY, server.url, client_document=True)
            oauth.require_sign_in(KEY, server.url, client=OwnClient(id="mine"))
            record = oauth_store.load(KEY, server.url)
            assert record is not None
            assert record.metadata_document is False and record.own_client is True

    @pytest.mark.parametrize(
        ("address", "public"),
        [
            ("https://algo.example.com", True),
            ("https://algo.example.com:8443/", True),
            ("https://203.0.113.9", False),
            ("https://8.8.8.8", True),
            ("http://algo.example.com", False),
            ("https://localhost", False),
            ("https://127.0.0.1:5000", False),
            ("https://127.1", False),
            ("https://10.0.0.5", False),
            ("https://192.168.1.20", False),
            ("https://algo.local", False),
            ("https://box.internal", False),
            ("https://algo", False),
            ("https://user:pw@algo.example.com", False),
            ("", False),
            (None, False),
        ],
    )
    def test_only_a_public_https_address_can_serve_the_document(
        self, address: Any, public: bool
    ) -> None:
        assert (oauth_discovery.public_https_origin(address) is not None) is public

    def test_a_refused_new_connector_frees_its_name_for_the_next_attempt(self, db) -> None:
        from services.agent.mcp import adding

        with fakes.FakeOAuthServer(client_id_metadata_document=True, deny=True) as server:
            server.add_client(DOCUMENT, f"{PUBLIC}{CALLBACK_PATH}")
            body = {"title": "Fal", "url": server.url, "auth_method": "oauth"}
            first = adding.start_sign_in(body, owner=ALICE, origin=PUBLIC, client_document=DOCUMENT)
            location = server.authorize(first["sign_in"]["authorization_url"])
            assert finish(ALICE, location)[0] == 400

            again = adding.start_sign_in(body, owner=ALICE, origin=PUBLIC, client_document=DOCUMENT)
            assert again["sign_in"]["flow_id"] != first["sign_in"]["flow_id"]
            assert params_of(again["sign_in"]["authorization_url"])["client_id"] == DOCUMENT


# ---------------------------------------------------------------------------
# Auto-connect
# ---------------------------------------------------------------------------


class TestAutoConnect:
    def test_gets_access_with_the_client_and_saves_nothing_by_itself(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            access = oauth.fetch_client_access(server.url, machine(server))
            assert access.authorization.removeprefix("Bearer ") in server.live_access_tokens()
            form = server.token_forms[-1]
            assert form["grant_type"] == "client_credentials"
            assert form["resource"] == server.url
            assert form["scope"] == "mcp:tools offline_access"
            assert "client_secret" not in form
            assert server.client_auths[-1] == "client_secret_basic"
            assert harness.sign_in_rows() == []
            assert CLIENT_SECRET not in repr(access)
            assert access.authorization not in repr(access)

    def test_saved_access_is_sent_and_holds_no_refresh_token(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            connected(server)
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN
            assert oauth.access_token(KEY, server.url) in server.live_access_tokens()
            record = oauth_store.load(KEY, server.url)
            assert record is not None
            assert record.grant == oauth_store.CLIENT_CREDENTIALS
            assert record.own_client is True and record.client_secret == CLIENT_SECRET
            assert record.tokens is not None and record.tokens.refresh is None
            assert harness.sign_in_rows() == [
                "mcp:fal:oauth",
                "mcp:fal:oauth:access",
                "mcp:fal:oauth:client_secret",
            ]

    def test_a_client_without_its_secret_is_refused_before_anything_is_sent(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            with pytest.raises(SignInError) as refused:
                oauth.fetch_client_access(server.url, OwnClient(id=CLIENT_ID))
            assert refused.value.status == 400
            assert server.counts["client_credentials"] == 0

    def test_a_refused_client_says_why_and_saves_nothing(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            server.add_client(CLIENT_ID, "", "the-real-secret")
            with pytest.raises(SignInError) as refused:
                oauth.fetch_client_access(server.url, OwnClient(id=CLIENT_ID, secret="wrong"))
            message = str(refused.value)
            assert "refused OpenAlgo's client ID and secret (HTTP 401)" in message
            assert "invalid_client" in message
            assert "wrong" not in message and "the-real-secret" not in message
            assert harness.sign_in_rows() == []

    def test_a_server_with_only_client_credentials_offers_no_browser_sign_in(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as server:
            harness.add_connector(server.url)
            meta = oauth.discover(server.url, None)
            assert meta is not None
            assert meta.browser is False and meta.client_credentials is True
            with pytest.raises(SignInError) as refused:
                oauth.start(KEY, server.url, owner=ALICE, origin=harness.ORIGIN)
            assert str(refused.value) == oauth.NOT_BROWSER
            connected(server)
            assert oauth.access_token(KEY, server.url) in server.live_access_tokens()

    def test_a_server_listing_no_grants_offers_no_client_credentials(self, db) -> None:
        with fakes.FakeOAuthServer() as server:
            meta = oauth.discover(server.url, None)
            assert meta is not None and meta.client_credentials is False

    def test_expiring_access_is_fetched_again_with_the_client(self, db, clock) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, expires_in=60) as server:
            harness.add_connector(server.url)
            first = connected(server).authorization.removeprefix("Bearer ")
            renewed = oauth.access_token(KEY, server.url)
            assert renewed != first and renewed in server.live_access_tokens()
            assert server.counts["client_credentials"] == 2
            assert server.counts["refresh"] == 0

    def test_a_renewal_asks_for_the_scope_a_reply_without_scope_granted(self, db, clock) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, expires_in=60) as server:
            harness.add_connector(server.url)
            connected(server)
            oauth.access_token(KEY, server.url)
            grants = [f for f in server.token_forms if f.get("grant_type") == "client_credentials"]
            first, renewal = [f.get("scope") for f in grants]
            assert first and renewal == first

    def test_a_refused_token_is_fetched_again_once(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            sent = connected(server).authorization.removeprefix("Bearer ")
            assert oauth.token_refused(KEY, server.url, sent) == "refreshed"
            again = oauth.access_token(KEY, server.url)
            assert again is not None and again != sent
            assert oauth.token_refused(KEY, server.url, again) == "ended"
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_EXPIRED

    def test_a_refused_renewal_ends_it_until_a_reconnect(self, db, clock) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, expires_in=60) as server:
            harness.add_connector(server.url)
            connected(server)
            server.client_credentials_status = 401
            with pytest.raises(SignInNeeded) as needed:
                oauth.access_token(KEY, server.url)
            assert needed.value.expired is True
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_EXPIRED

            server.client_credentials_status = None
            oauth.reconnect_client(KEY, server.url)
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN

    def test_a_server_that_fails_for_now_keeps_the_access_it_has(self, db, clock) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, expires_in=600) as server:
            harness.add_connector(server.url)
            first = connected(server).authorization.removeprefix("Bearer ")
            server.client_credentials_status = 503
            clock.now += 600 - oauth.REFRESH_MARGIN_S + 1
            assert oauth.access_token(KEY, server.url) == first
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN

    def test_signing_out_keeps_the_client_for_a_reconnect(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            connected(server)
            oauth.sign_out(KEY, server.url)
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_NEEDS_SIGN_IN
            oauth.reconnect_client(KEY, server.url)
            assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN

    def test_a_reconnect_overlapping_a_new_client_keeps_the_new_client(self, db) -> None:
        gate = threading.Event()
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            connected(server)
            server.add_client("replacement", "", "replacement-secret")
            replacement = oauth.fetch_client_access(
                server.url, OwnClient(id="replacement", secret="replacement-secret")
            )
            server.before_token = gate
            asked = len(server.token_forms)
            refused: list[SignInError] = []

            def reconnect() -> None:
                try:
                    oauth.reconnect_client(KEY, server.url)
                except SignInError as exc:
                    refused.append(exc)

            thread = threading.Thread(target=reconnect, daemon=True)
            thread.start()
            deadline = time.monotonic() + 10
            while len(server.token_forms) == asked and time.monotonic() < deadline:
                time.sleep(0.01)
            oauth.save_client_access(KEY, replacement)
            gate.set()
            thread.join(15)

            assert [str(exc) for exc in refused] == [oauth.SIGN_IN_CHANGED]
            record = oauth_store.load(KEY, server.url)
            assert record is not None and record.client_id == "replacement"

    def test_a_reconnect_without_a_saved_client_asks_to_set_it_up(self, db) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as server:
            harness.add_connector(server.url)
            with pytest.raises(SignInError) as refused:
                oauth.reconnect_client(KEY, server.url)
            assert str(refused.value) == oauth.NO_SAVED_CLIENT

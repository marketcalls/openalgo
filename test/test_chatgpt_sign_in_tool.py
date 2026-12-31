"""The ChatGPT sign-in tool a remote or Docker install hands to the trader.

``scripts/chatgpt_sign_in.py`` runs on the trader's own computer, signs in with
the same documented flow as the server, and uploads the sign-in with a
single-use import code. Here it signs in against a ``SyntheticIssuer`` on
127.0.0.1, with a stand-in for the browser, and uploads to this blueprint served
on 127.0.0.1. Nothing talks to OpenAI.
"""

from __future__ import annotations

import ast
import http.client
import importlib.util
import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
import pytz
from chatgpt_siwc_fakes import ALL_SCOPES, DIRECT, ISSUED_CLIENT_ID, MemoryStore, SyntheticIssuer
from flask import Flask
from werkzeug.serving import make_server

import blueprints.agent as agent_routes
from limiter import limiter
from services.agent import chatgpt_oauth, chatgpt_transfer

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

TOOL_PATH = Path(__file__).resolve().parents[1] / "scripts" / "chatgpt_sign_in.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("chatgpt_sign_in_tool", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def get(url: str) -> tuple[int, str | None]:
    parts = urlsplit(url)
    assert parts.hostname is not None, url
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    try:
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        connection.request("GET", target)
        response = connection.getresponse()
        response.read()
        return response.status, response.getheader("Location")
    finally:
        connection.close()


class Browser:
    """The trader's browser: opens the tool's start page and approves on OpenAI's."""

    def __init__(self, issuer: SyntheticIssuer, **approve: object) -> None:
        self.issuer = issuer
        self.approve = approve
        self.authorize_url = ""
        self.callback_status: int | None = None

    def __call__(self, start_url: str) -> bool:
        status, location = get(start_url)
        assert status == 302
        self.authorize_url = location or ""
        callback = self.issuer.approve(self.authorize_url, **self.approve)
        self.callback_status, _ = get(callback)
        return True


@pytest.fixture
def store(monkeypatch):
    memory = MemoryStore()
    monkeypatch.setattr(chatgpt_oauth, "_store", memory)
    chatgpt_oauth._reset_for_tests()
    chatgpt_transfer._reset_for_tests()
    yield memory
    chatgpt_oauth._reset_for_tests()
    chatgpt_transfer._reset_for_tests()


@pytest.fixture
def issuer(store):
    server = SyntheticIssuer()
    chatgpt_oauth.use_test_issuer(server.origin)
    yield server
    chatgpt_oauth.use_test_issuer(None)
    server.close()


@pytest.fixture
def said():
    return []


def sign_in(issuer, tmp_path, said, **approve):
    browser = Browser(issuer, **approve)
    record = tool.sign_in(
        config_dir=tmp_path / "config",
        open_browser=browser,
        port=0,
        timeout=20,
        issuer=issuer.origin,
        say=said.append,
    )
    return record, browser


@pytest.fixture
def server(monkeypatch, store):
    """This blueprint served on 127.0.0.1, as the trader's OpenAlgo server."""
    monkeypatch.setattr(limiter, "enabled", False)
    application = Flask(__name__)
    application.config.update(TESTING=True, SECRET_KEY="sign-in-tool-tests")
    application.register_blueprint(agent_routes.agent_bp)
    http_server = make_server("127.0.0.1", 0, application, threaded=True)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    admin = application.test_client()
    with admin.session_transaction() as flask_session:
        flask_session["logged_in"] = True
        flask_session["user"] = "sign-in-tool-tests"
        flask_session["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    yield f"http://127.0.0.1:{http_server.server_port}", admin
    http_server.shutdown()
    http_server.server_close()


def import_code(admin) -> str:
    return admin.post("/agent/api/chatgpt/import-code").get_json()["data"]["code"]


class TestSigningIn:
    def test_the_documented_first_registration_and_record(self, issuer, tmp_path, said):
        record, browser = sign_in(issuer, tmp_path, said)

        asked = query(browser.authorize_url)
        assert asked["client_id"] == "dynamic_agent_client"
        assert asked["agent_name_hint"] == "openalgo"
        assert asked["response_type"] == "code"
        assert asked["scope"] == (
            "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
        )
        assert asked["resource"] == f"{issuer.origin}/v1"
        assert asked["code_challenge_method"] == "S256"
        assert urlsplit(asked["redirect_uri"]).hostname == "127.0.0.1"
        assert urlsplit(asked["redirect_uri"]).path == "/auth/callback"
        assert tool.HOST_ID_PATTERN.fullmatch(asked["ext_agent_host_id"])
        assert browser.callback_status == 200

        (exchange,) = issuer.token_posts("authorization_code")
        assert exchange["client_id"] == ISSUED_CLIENT_ID
        assert exchange["redirect_uri"] == asked["redirect_uri"]
        assert "client_secret" not in exchange

        assert set(record) == {
            "issuer",
            "subject",
            "client_id",
            "ext_agent_host_id",
            "id_token",
            "access_token",
            "refresh_token",
            "token_type",
            "expires_in",
            "scopes",
            "saved_at",
            "email",
        }
        assert record["client_id"] == ISSUED_CLIENT_ID
        assert record["ext_agent_host_id"] == asked["ext_agent_host_id"]
        assert record["subject"] == "user-1"
        assert DIRECT in record["scopes"]
        assert record["saved_at"].endswith("Z")

    def test_a_second_run_uses_the_issued_client_and_the_same_host(self, issuer, tmp_path, said):
        _first, first = sign_in(issuer, tmp_path, said)
        _second, second = sign_in(issuer, tmp_path, said)

        asked = query(second.authorize_url)
        assert asked["client_id"] == ISSUED_CLIENT_ID
        assert "agent_name_hint" not in asked
        assert asked["ext_agent_host_id"] == query(first.authorize_url)["ext_agent_host_id"]

    def test_a_denied_sign_in_stops_without_an_exchange(self, issuer, tmp_path, said):
        with pytest.raises(tool.ToolError) as caught:
            sign_in(issuer, tmp_path, said, deny=True)

        assert str(caught.value) == tool.NOT_APPROVED
        assert issuer.token_posts("authorization_code") == []

    def test_a_sign_in_without_plan_usage_is_refused(self, issuer, tmp_path, said):
        with pytest.raises(tool.ToolError) as caught:
            sign_in(issuer, tmp_path, said, scopes=[s for s in ALL_SCOPES if s != DIRECT])

        assert str(caught.value) == tool.NO_PLAN

    def test_a_first_registration_needs_an_issued_client(self, issuer, tmp_path, said):
        with pytest.raises(tool.ToolError) as caught:
            sign_in(issuer, tmp_path, said, callback_client_id=None)

        assert str(caught.value) == tool.REGISTRATION_INCOMPLETE

    def test_a_wrong_state_is_refused_and_the_sign_in_keeps_waiting(self, issuer, tmp_path, said):
        browser = Browser(issuer, state="forged")
        with pytest.raises(tool.ToolError) as caught:
            tool.sign_in(
                config_dir=tmp_path / "config",
                open_browser=browser,
                port=0,
                timeout=1,
                issuer=issuer.origin,
                say=said.append,
            )

        assert browser.callback_status == 400
        assert str(caught.value) == tool.TIMED_OUT

    def test_the_host_id_and_registration_files_are_private(self, issuer, tmp_path, said):
        sign_in(issuer, tmp_path, said)

        config = tmp_path / "config"
        assert tool.HOST_ID_PATTERN.fullmatch((config / "host_id").read_text())
        assert json.loads((config / "client.json").read_text()) == {"client_id": ISSUED_CLIENT_ID}
        if os.name != "nt":
            assert (config.stat().st_mode & 0o777) == 0o700
            assert ((config / "host_id").stat().st_mode & 0o777) == 0o600

    def test_nothing_printed_carries_a_secret(self, issuer, tmp_path, said):
        record, browser = sign_in(issuer, tmp_path, said)

        printed = "\n".join(said)
        asked = query(browser.authorize_url)
        for secret in (
            record["access_token"],
            record["refresh_token"],
            record["id_token"],
            asked["state"],
            asked["nonce"],
            asked["code_challenge"],
        ):
            assert secret not in printed
        assert "http://127.0.0.1:" in printed


class TestSavingAndUploading:
    def test_a_saved_record_is_private_and_loads_back(self, issuer, tmp_path, said):
        record, _browser = sign_in(issuer, tmp_path, said)
        path = tmp_path / "chatgpt-sign-in.json"

        tool.save(path, record)

        assert tool.load(path) == record
        if os.name != "nt":
            assert (path.stat().st_mode & 0o777) == 0o600
        assert list(tmp_path.glob(".chatgpt-sign-in.json.*")) == []

    def test_a_file_that_is_not_a_record_is_refused(self, tmp_path):
        path = tmp_path / "other.json"
        path.write_text("{}")

        with pytest.raises(tool.ToolError):
            tool.load(path)

    @pytest.mark.parametrize(
        "server",
        [
            "http://openalgo.example.com",
            "ftp://openalgo.example.com",
            "https://user:pass@openalgo.example.com",
            "https://openalgo.example.com/?next=x",
            "openalgo.example.com",
            "",
        ],
    )
    def test_only_https_or_this_computer_is_accepted(self, server):
        with pytest.raises(tool.ToolError) as caught:
            tool.import_url(server)

        assert str(caught.value) == tool.BAD_SERVER

    @pytest.mark.parametrize(
        ("server", "url"),
        [
            (
                "https://openalgo.example.com",
                "https://openalgo.example.com/agent/api/chatgpt/import",
            ),
            ("https://example.com/algo/", "https://example.com/algo/agent/api/chatgpt/import"),
            ("http://127.0.0.1:5000", "http://127.0.0.1:5000/agent/api/chatgpt/import"),
            ("http://localhost:5000", "http://localhost:5000/agent/api/chatgpt/import"),
        ],
    )
    def test_the_import_address(self, server, url):
        assert tool.import_url(server) == url

    def test_the_upload_is_stored_and_renewed_with_the_servers_host_id(
        self, issuer, tmp_path, said, server, store
    ):
        address, admin = server
        record, _browser = sign_in(issuer, tmp_path, said)
        code = import_code(admin)
        asked: list[str] = []

        def ask(prompt: str) -> str:
            asked.append(prompt)
            return code

        assert tool.upload(address, record, ask_code=ask, say=said.append) is True

        assert len(asked) == 1
        assert said[-1] == agent_routes.CHATGPT_IMPORT_STORED
        kept = store.record()
        server_host = store.settings[chatgpt_oauth.SETTING_HOST_ID]
        assert kept["host_id"] == server_host != record["ext_agent_host_id"]
        assert kept["transferred"] is True
        assert kept["client_id"] == ISSUED_CLIENT_ID

        kept["tokens"]["expires_at"] = 0
        store.put(kept)
        chatgpt_oauth._reset_for_tests()
        chatgpt_oauth.access_token()
        assert issuer.refresh_presented == [record["refresh_token"]]
        assert store.record()["host_id"] == server_host

    def test_a_wrong_code_is_asked_again_and_spends_nothing(
        self, issuer, tmp_path, said, server, store
    ):
        address, admin = server
        record, _browser = sign_in(issuer, tmp_path, said)
        answers = iter(["AAAAA-AAAAA-AAAAA-AAAAA", import_code(admin)])

        assert tool.upload(address, record, ask_code=lambda _p: next(answers), say=said.append)

        assert agent_routes.CHATGPT_IMPORT_CODE_REFUSED in said
        assert store.record() is not None

    def test_a_record_the_server_refuses_ends_the_upload(
        self, issuer, tmp_path, said, server, store
    ):
        address, admin = server
        record, _browser = sign_in(issuer, tmp_path, said)
        record["subject"] = "someone-else"

        uploaded = tool.upload(
            address, record, ask_code=lambda _p: import_code(admin), say=said.append
        )

        assert uploaded is False
        assert store.record() is None

    def test_a_server_that_cannot_check_the_sign_in_now_is_tried_again_with_a_new_code(
        self, issuer, tmp_path, said, server, store
    ):
        address, admin = server
        record, _browser = sign_in(issuer, tmp_path, said)
        issuer.knobs.jwks_status = 503
        asked: list[str] = []

        def ask(_prompt: str) -> str:
            if asked:
                issuer.knobs.jwks_status = 200
            asked.append(import_code(admin))
            return asked[-1]

        assert tool.upload(address, record, ask_code=ask, say=said.append) is True

        assert len(asked) == 2
        assert chatgpt_oauth._KEYS_UNAVAILABLE in said
        assert said[said.index(chatgpt_oauth._KEYS_UNAVAILABLE) + 1] == tool.NEW_CODE
        assert store.record() is not None

    def test_a_server_that_stays_unavailable_ends_after_the_last_code(
        self, issuer, tmp_path, said, server, store
    ):
        address, admin = server
        record, _browser = sign_in(issuer, tmp_path, said)
        issuer.knobs.jwks_status = 503
        asked: list[str] = []

        def ask(_prompt: str) -> str:
            asked.append(import_code(admin))
            return asked[-1]

        assert tool.upload(address, record, ask_code=ask, say=said.append) is False

        assert len(asked) == tool.CODE_ATTEMPTS
        assert said.count(tool.NEW_CODE) == tool.CODE_ATTEMPTS - 1
        assert store.record() is None

    def test_a_saved_file_too_old_to_renew_is_refused_before_any_code_is_asked(self, tmp_path):
        path = tmp_path / "chatgpt-sign-in.json"
        old = time.gmtime(time.time() - tool.REFRESH_TOKEN_LIFETIME_SECONDS - 3600)
        recent = time.gmtime(time.time() - 86_400)
        record = {"refresh_token": "rt", "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", old)}
        path.write_text(json.dumps(record))

        with pytest.raises(tool.ToolError) as caught:
            tool.load(path)

        assert str(caught.value) == tool.TOO_OLD.format(path=path)
        record["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", recent)
        path.write_text(json.dumps(record))
        assert tool.load(path) == record

    def test_an_unreachable_server_says_so(self, issuer, tmp_path, said):
        record, _browser = sign_in(issuer, tmp_path, said)

        with pytest.raises(tool.ToolError) as caught:
            tool.upload("http://127.0.0.1:9", record, ask_code=lambda _p: "AAAAA", say=said.append)

        assert "your OpenAlgo server" in str(caught.value)

    def test_the_command_line_refuses_plain_http_before_signing_in(self, monkeypatch, capsys):
        def forbidden(**_kwargs):
            raise AssertionError("signed in before checking the server address")

        monkeypatch.setattr(tool, "sign_in", forbidden)

        assert tool.main(["--server", "http://openalgo.example.com"]) == 1
        assert tool.BAD_SERVER in capsys.readouterr().out

    def test_the_command_line_needs_a_destination(self, capsys):
        with pytest.raises(SystemExit):
            tool.main([])
        with pytest.raises(SystemExit):
            tool.main(["--save", "x.json", "--server", "https://openalgo.example.com"])


class TestTheToolItself:
    def test_it_uses_only_the_standard_library(self):
        tree = ast.parse(TOOL_PATH.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        assert imported <= set(sys.stdlib_module_names) | {"__future__"}

    def test_it_parses_as_python_3_8(self):
        ast.parse(TOOL_PATH.read_text(encoding="utf-8"), feature_version=(3, 8))

    def test_it_uses_the_documented_endpoints_and_nothing_borrowed(self):
        source = TOOL_PATH.read_text(encoding="utf-8")

        assert 'ISSUER = "https://auth.openai.com"' in source
        assert 'RESOURCE = "https://api.openai.com/v1"' in source
        assert 'CALLBACK_HOST = "127.0.0.1"' in source
        for needle in ("backend-api", "codex", "localhost:1455", "client_secret"):
            assert needle not in source.lower()

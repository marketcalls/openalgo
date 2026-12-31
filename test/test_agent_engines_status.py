"""Sign-in status is asked of the CLI, read from recorded answers, and unknown
whenever the answer is late or unreadable. Sign-in links are shown only when
they pass the engine's allowlist.

The CLIs are the offline fakes in ``test/fixtures/engines``; their answers are
the ones the real CLIs print, recorded in each fake's docstring.
"""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import time
from pathlib import Path

import pytest
from agent_engines_harness import FIXTURES, PROVIDER_KEYS, calls, isolate, set_knobs

from services.agent.engines import discovery
from services.agent.engines.procs import ProbeOutput, child_env, probe_dirs
from services.agent.engines.spec import all_specs, get_spec
from services.agent.engines.status import (
    check_sign_in,
    parse_claude_auth_status,
    parse_codex_login_status,
    parse_grok_models,
)


def said(stdout="", stderr="", returncode=0):
    return ProbeOutput(returncode=returncode, stdout=stdout, stderr=stderr)


CLAUDE_IN = '{"loggedIn":true,"authMethod":"claude.ai","apiProvider":"firstParty"}'
CLAUDE_OUT = '{"loggedIn":false,"authMethod":"none","apiProvider":"firstParty"}'


def test_claude_signed_in_and_out():
    assert parse_claude_auth_status(said(CLAUDE_IN)).signed_in is True
    assert parse_claude_auth_status(said(CLAUDE_IN)).account == {"method": "subscription"}
    assert parse_claude_auth_status(said(CLAUDE_OUT, returncode=1)).signed_in is False


def test_claude_account_fields_are_bounded():
    payload = (
        '{"loggedIn":true,"authMethod":"api_key","email":"alice@example.com",'
        '"orgName":"Example\\u200bTrading"}'
    )
    status = parse_claude_auth_status(said(payload))

    assert status.account == {"email": "alice@example.com", "method": "api_key"}


@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        "",
        "[]",
        '{"loggedIn":"yes"}',
        '{"authMethod":"claude.ai"}',
        '{"loggedIn":true',
    ],
)
def test_malformed_claude_status_is_unknown(stdout):
    assert parse_claude_auth_status(said(stdout)).signed_in is None


@pytest.mark.parametrize(
    ("stderr", "code", "expected", "method"),
    [
        ("Logged in using ChatGPT\n", 0, True, "subscription"),
        ("Logged in using an API key - sk-proj-***ABCD\n", 0, True, "api_key"),
        ("API key configured - sk-proj-***ABCD\n", 0, True, "api_key"),
        ("Not logged in\n", 1, False, None),
        ("Error checking login status: failed to parse\n", 1, False, None),
        ("Not logged in\n", 0, None, None),
        ("Logged in using ChatGPT\n", 1, None, None),
        ("<<<unexpected>>>\n", 0, None, None),
    ],
)
def test_codex_login_status(stderr, code, expected, method):
    status = parse_codex_login_status(said(stderr=stderr, returncode=code))
    assert status.signed_in is expected
    if method:
        assert status.account["method"] == method


@pytest.mark.parametrize(
    ("text", "expected", "method"),
    [
        ("You are logged in with alice@example.com.\n", True, "subscription"),
        ("You are using XAI_API_KEY.\n", True, "api_key"),
        ("You are authenticated via deployment key.\n", True, "subscription"),
        ("You are not authenticated.\n", False, None),
        ("Not logged in. Run `grok login`.\n", False, None),
        ("Token expired. Run `grok login`.\n", False, None),
        ("Your auth token is invalid or expired. Run `grok login`.\n", False, None),
        ("<<<unexpected>>>\n", None, None),
    ],
)
def test_grok_models_status(text, expected, method):
    status = parse_grok_models(said(text))
    assert status.signed_in is expected
    if method:
        assert status.account["method"] == method


@pytest.fixture
def engines(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path)
    for name in PROVIDER_KEYS:
        monkeypatch.setenv(name, f"secret-{name}")
    return iso


def status_of(kind, iso, *, timeout=None):
    spec = get_spec(kind)
    dirs = discovery.build_search_path(login_shell=False)
    [candidate] = discovery.find_candidates(spec, dirs)
    argv = discovery.resolve_command(candidate, dirs=dirs)
    cwd, tmp = probe_dirs()
    env = child_env(spec, "status", search_path=os.pathsep.join(dirs), tmp_dir=tmp)
    return check_sign_in(spec, argv, env=env, cwd=cwd, timeout=timeout)


def test_claude_status_comes_from_the_cli_with_the_turn_environment(engines):
    set_knobs(engines.home, "claude", status="email")
    status = status_of("claude_code", engines)

    assert status.signed_in is True
    assert status.account["email"] == "alice@example.com"
    [call] = calls(engines.home, "claude")
    assert call["argv"] == ["auth", "status", "--json"]
    assert "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS" in call["env_names"]
    assert not set(call["env_names"]) & set(PROVIDER_KEYS)


def test_malformed_claude_json_from_the_cli_is_unknown_with_a_sentence(engines):
    set_knobs(engines.home, "claude", status="malformed")
    status = status_of("claude_code", engines)

    assert status.signed_in is None
    assert "could not read" in status.detail


def test_an_older_claude_without_auth_status_is_unknown(engines):
    set_knobs(engines.home, "claude", status="unsupported")
    assert status_of("claude_code", engines).signed_in is None


def test_a_refused_cli_is_not_asked_and_its_answer_says_it_is_refused(tmp_path):
    spec = get_spec("antigravity")
    assert spec.status is not None
    kept_off = dataclasses.replace(
        spec, status=dataclasses.replace(spec.status, refuse=lambda: "Kept off.")
    )

    status = check_sign_in(kept_off, [str(tmp_path / "missing.exe")], env={}, cwd=tmp_path)

    assert (status.signed_in, status.detail, status.refused) == (None, "Kept off.", True)


def test_what_the_cli_answered_is_not_a_refusal():
    assert parse_claude_auth_status(said(CLAUDE_OUT)).refused is False


def test_a_status_timeout_is_unknown_never_signed_out(engines):
    set_knobs(engines.home, "codex", status="hang")
    started = time.monotonic()
    status = status_of("codex", engines, timeout=1)

    assert status.signed_in is None
    assert "took longer than 1 seconds" in status.detail
    assert time.monotonic() - started < 15


def test_codex_signed_out_is_believed_at_once(engines):
    set_knobs(engines.home, "codex", status="out")
    assert status_of("codex", engines).signed_in is False
    assert len(calls(engines.home, "codex")) == 1


def test_grok_signed_out_must_be_seen_twice(engines):
    set_knobs(engines.home, "grok", status="out")
    assert status_of("grok", engines).signed_in is False
    assert [c["argv"] for c in calls(engines.home, "grok")] == [["models"], ["models"]]


def test_grok_refreshing_its_token_on_the_first_call_reads_as_signed_in(engines):
    set_knobs(engines.home, "grok", status="refresh")
    assert status_of("grok", engines).signed_in is True
    assert len(calls(engines.home, "grok")) == 2


def test_grok_signed_in_asks_once(engines):
    set_knobs(engines.home, "grok", status="in")
    assert status_of("grok", engines).signed_in is True
    assert len(calls(engines.home, "grok")) == 1


def test_grok_status_never_sees_the_xai_key(engines):
    status_of("grok", engines)
    [call] = calls(engines.home, "grok")
    assert "XAI_API_KEY" not in call["env_names"]


CODEX_LINK = "https://auth.openai.com/codex/device"


@pytest.mark.parametrize(
    "url",
    [
        CODEX_LINK,
        CODEX_LINK + "/",
    ],
)
def test_codex_device_links_on_the_allowlist(url):
    assert get_spec("codex").sign_in.accept_link(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://auth.openai.com/codex/device",
        "https://auth.openai.com.example.com/codex/device",
        "https://evil.example/codex/device",
        "https://user@auth.openai.com/codex/device",
        "https://auth.openai.com:8443/codex/device",
        "https://auth.openai.com/codex/device#frag",
        "https://auth.openai.com/codex/device?next=https://evil.example",
        "https://auth.openai.com/oauth/authorize",
        "https://auth.openai.com/codex/device\nhttps://evil.example",
        "javascript:alert(1)",
        "https://auth.openai.com/" + "a" * 2100,
        r"https://auth.openai.com\@evil.example/codex/device",
        r"https://evil.example\auth.openai.com/codex/device",
        r"https://auth.openai.com/codex\device",
        "https://auth%2Eopenai.com/codex/device",
        "https://auth.openai.com/codex/device?x=%2F",
        "https://auth.openai.com./codex/device",
        "https://auth_openai.com/codex/device",
    ],
)
def test_codex_links_off_the_allowlist(url):
    assert get_spec("codex").sign_in.accept_link(url) is None


@pytest.mark.parametrize(
    "url",
    [
        r"https://evil.example\.x.ai/device",
        r"https://evil.example\.accounts.x.ai/device",
        r"https://evil.example\.grok.com/device",
        "https://evil.example%2F.x.ai/device",
        "https://evil.example%5C.x.ai/device",
        "https://evil.example%2f.grok.com/device",
        "https://accounts.x.ai/device?user_code=ABCD%2D1234",
        "https://accounts.x.ai./device",
        "https://-evil.x.ai/device",
        "https://accounts..x.ai/device",
    ],
)
def test_grok_links_a_browser_would_open_elsewhere_are_refused(url):
    """A browser reads a backslash as a path separator and decodes a percent-encoded
    host, so each of these would open a site off the allowlist (or an unreadable one)."""
    link = get_spec("grok").sign_in.link
    assert link is not None
    assert link.accept(url) is None
    assert get_spec("grok").sign_in.accept_link(url, "ABCD-1234") is None


def test_grok_links_must_carry_the_code_they_were_shown_with():
    sign_in = get_spec("grok").sign_in
    url = "https://accounts.x.ai/device?user_code=ABCD-1234"

    assert sign_in.accept_link(url, "ABCD-1234") == url
    assert sign_in.accept_link(url, "WXYZ-9876") is None
    assert sign_in.accept_link("https://x.ai/device", None) == "https://x.ai/device"
    assert sign_in.accept_link("https://evilx.ai/device", None) is None
    assert sign_in.accept_link(url + "&user_code=ABCD-1234", "ABCD-1234") is None
    assert sign_in.accept_link("https://grok.com/device?redirect=x", None) is None


def test_device_codes():
    assert get_spec("codex").sign_in.accept_code("ABCD-12345")
    assert not get_spec("codex").sign_in.accept_code("ABCD 1234")
    assert not get_spec("codex").sign_in.accept_code("abcd-1234")
    assert get_spec("grok").sign_in.accept_code("ABCD-1234")
    assert not get_spec("grok").sign_in.accept_code("ABCD-1234\nhttps://evil.example")


def test_only_codex_and_grok_logins_are_started_by_openalgo():
    claude, codex, grok = (get_spec(k).sign_in for k in ("claude_code", "codex", "grok"))

    assert claude.kind == "terminal" and not claude.started_by_openalgo
    assert claude.terminal_args == ("auth", "login")
    assert claude.link is None and claude.login_args is None
    assert codex.login_args == ("login", "--device-auth") and codex.started_by_openalgo
    assert grok.login_args == ("login", "--device-auth") and grok.started_by_openalgo


@pytest.mark.parametrize(
    ("kind", "line", "version"),
    [
        ("claude_code", "2.1.284 (Claude Code)\n", "2.1.284"),
        ("codex", "codex-cli 0.165.0\n", "0.165.0"),
        ("grok", "grok 1.0.41 (4220f3b224a6)\n", "1.0.41"),
        ("grok", "grok 1.0.41\n", "1.0.41"),
    ],
)
def test_version_lines_the_clis_print(kind, line, version):
    assert get_spec(kind).version_from(line) == version


@pytest.mark.parametrize("kind", ["claude_code", "codex", "grok"])
@pytest.mark.parametrize(
    "line",
    [
        "curl 8.4.0 (x86_64-pc-linux-gnu) libcurl/8.4.0 OpenSSL/3.0.13",
        "my-codex-cli 0.165.0",
        "2.1.284 (Claude Code) extra",
        "v22.11.0",
    ],
)
def test_another_programs_version_line_is_refused(kind, line):
    assert get_spec(kind).version_from(line) is None


def test_engine_names_are_plain_text():
    for spec in all_specs():
        assert re.fullmatch(r"[A-Za-z][A-Za-z ]{1,30}", spec.title)
        assert not any(
            hasattr(spec, field) for field in ("logo", "icon", "color", "colour", "brand")
        )
    assert [spec.title for spec in all_specs()] == [
        "Claude Code",
        "Codex",
        "Grok Build",
        "OpenCode",
        "Antigravity",
        "Grok Build SDK",
    ]


ENGINE_SOURCES = sorted(
    (Path(__file__).resolve().parent.parent / "services" / "agent" / "engines").rglob("*.py")
)
FIXTURE_SOURCES = sorted(FIXTURES.rglob("*.py"))


@pytest.mark.parametrize("path", ENGINE_SOURCES + FIXTURE_SOURCES, ids=lambda p: p.name)
def test_no_engine_file_names_a_credential_store_or_an_enterprise_path(path):
    text = path.read_text(encoding="utf-8")
    for needle in (
        ".credentials.json",
        "auth.json",
        "Keychain",
        "keyring.get",
        "dotenv",
        "enterprise/",
        chr(0x2013),
        chr(0x2014),
    ):
        assert needle not in text, f"{path.name} mentions {needle!r}"


def test_fakes_run_without_the_repository_on_their_path(tmp_path):
    import subprocess

    env = {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PATH": ""}
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    out = subprocess.run(
        [sys.executable, str(FIXTURES / "fake_claude.py"), "--version"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.stdout.strip() == "2.1.300 (Claude Code)"

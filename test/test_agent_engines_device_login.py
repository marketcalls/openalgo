"""A vendor CLI's own device sign-in and sign-out, started from Agent settings.

OpenAlgo starts ``codex login --device-auth`` or ``grok login --device-auth``,
shows only a page on the vendor's own hosts and a code in the vendor's format,
never logs either, kills the whole process tree on cancel or expiry, and takes
the outcome only from the CLI's own status command.

HOME, PATH and the scratch root are the test's own; the CLIs are the offline
fakes in ``test/fixtures/engines``, played by the ``login`` and ``logout``
knobs of ``fake_device_login.py``.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import pytest
from agent_engines_harness import (
    IS_WINDOWS,
    PROVIDER_KEYS,
    calls,
    isolate,
    sample_env_names,
    set_knobs,
    wait_until,
)

from services.agent.engines import device_login, discovery, procs
from services.agent.engines.device_login import (
    LoginStatus,
    Prompt,
    SignInRefused,
    scan_output,
    terminal_text,
)
from services.agent.engines.spec import ENGINE_KINDS, SignIn, UnknownEngine, all_specs, get_spec

CODEX_PAGE = "https://auth.openai.com/codex/device"
CODEX_CODE = "0CSG-0IXIM"
GROK_PAGE = "https://accounts.x.ai/device"
GROK_CODE = "WDJB-MJHT"
LEAK = "secret-token-fixture"
CLI = {"codex": "codex", "grok": "grok"}
LOGIN = ["login", "--device-auth"]
STATUS_ARGS = {"codex": ["login", "status"], "grok": ["models"]}
#: xAI publishes no Windows installer, so OpenAlgo never runs Grok there.
POSIX_GROK = pytest.mark.skipif(IS_WINDOWS, reason="Grok Build has no Windows installer")
FLOW_KINDS = ("codex",) if IS_WINDOWS else ("codex", "grok")
BOTH_KINDS = ["codex", pytest.param("grok", marks=POSIX_GROK)]


def settle() -> None:
    if any(discovery.current_state(kind) for kind in ENGINE_KINDS):
        assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


@pytest.fixture
def engines(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path)
    device_login.reset_state()
    yield iso
    device_login.reset_state()
    settle()


def refreshed() -> None:
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


def until(kind: str, *states: str, timeout: float = 60) -> LoginStatus:
    assert wait_until(lambda: device_login.status(kind).state in states, timeout), (
        device_login.status(kind)
    )
    return device_login.status(kind)


def finished(kind: str, timeout: float = 60) -> LoginStatus:
    assert wait_until(lambda: not device_login.status(kind).live, timeout), device_login.status(
        kind
    )
    return device_login.status(kind)


def approve(home: Path, cli: str) -> None:
    (home / ".oa-fake" / f"{cli}-approve").write_text("approved", encoding="utf-8")


def argvs(home: Path, cli: str) -> list[list[str]]:
    return [call["argv"] for call in calls(home, cli) if call["argv"] != ["--version"]]


def calls_since(home: Path, cli: str, mark: int, count: int) -> list[list[str]]:
    """The ``count`` commands a flow ran after ``mark``, once the refresh it asked
    for (whose own status commands come after them) has finished."""
    settle()
    return argvs(home, cli)[mark : mark + count]


def login_pid(home: Path, cli: str) -> int:
    return next(call["pid"] for call in calls(home, cli) if call["argv"] == LOGIN)


def process_gone(pid: int, timeout: float = 15) -> bool:
    psutil = pytest.importorskip("psutil")

    def check() -> bool:
        try:
            return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return True

    return wait_until(check, timeout)


def codex_prompt(page: str = CODEX_PAGE, code: str = CODEX_CODE) -> str:
    return (
        "Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
        f"1. Open this link in your browser\n   \x1b[94m{page}\x1b[0m\n\n"
        f"2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n"
        f"   \x1b[94m{code}\x1b[0m\n"
    )


def grok_prompt(page: str = GROK_PAGE, code: str = GROK_CODE) -> str:
    return (
        f"\nTo sign in, open this URL in your browser:\n    \x1b[1m{page}\x1b[0m\n\n"
        f"Then enter this code:\n    {code}\nWaiting for authorization...\n"
    )


def shown_prompt(sign_in: SignIn, text: str) -> Prompt:
    prompt = scan_output(sign_in, text).prompt
    assert prompt is not None
    return prompt


def test_codex_page_and_code_are_read_from_whole_lines_only():
    sign_in = get_spec("codex").sign_in

    found = scan_output(sign_in, codex_prompt())
    assert found.prompt is not None and not found.refused
    assert (found.prompt.link, found.prompt.code) == (CODEX_PAGE, CODEX_CODE)
    assert shown_prompt(sign_in, f"  {CODEX_PAGE}\r\n  {CODEX_CODE}\r\n").code == CODEX_CODE
    assert scan_output(sign_in, codex_prompt().replace("0IXIM\x1b[0m\n", "0IXI")).prompt is None
    assert scan_output(sign_in, f"{CODEX_PAGE}\nsecret-token-value\n").prompt is None
    assert shown_prompt(sign_in, f"{CODEX_PAGE}/\n{CODEX_CODE}\n").link == f"{CODEX_PAGE}/"


@pytest.mark.parametrize(
    "page",
    [
        "http://auth.openai.com/codex/device",
        "https://evil.example/codex/device",
        "https://auth.openai.com.evil.test/codex/device",
        "https://auth.openai.com/codex/device?token=secret",
        "https://auth.openai.com/codex/device#token",
        "https://user@auth.openai.com/codex/device",
        "https://auth.openai.com:8443/codex/device",
        "https://auth.openai.com/elsewhere",
        "https://chat.openai.com/codex/device",
        "https://auth.openai.com/codex/device?x=%2F",
        "https://auth%2Eopenai.com/codex/device",
        r"https://evil.example\auth.openai.com/codex/device",
    ],
)
def test_a_codex_page_off_its_rules_is_refused(page):
    found = scan_output(get_spec("codex").sign_in, codex_prompt(page=page))
    assert found.prompt is None and found.refused


def test_grok_page_and_code_including_the_link_that_carries_the_code():
    sign_in = get_spec("grok").sign_in

    found = shown_prompt(sign_in, grok_prompt())
    assert (found.link, found.code) == (GROK_PAGE, GROK_CODE)
    other = shown_prompt(sign_in, grok_prompt(page="https://auth.x.ai/device"))
    assert other.link == "https://auth.x.ai/device"
    complete = f"{GROK_PAGE}?user_code={GROK_CODE}"
    assert shown_prompt(sign_in, grok_prompt(page=complete)).link == complete
    mismatch = scan_output(sign_in, grok_prompt(page=f"{GROK_PAGE}?user_code=ZZZZ-ZZZZ"))
    assert mismatch.prompt is None and mismatch.refused
    assert scan_output(sign_in, f"{GROK_PAGE}\nWDJB-MJ").prompt is None


@pytest.mark.parametrize(
    "page",
    [
        "http://accounts.x.ai/device",
        "https://x.ai.evil.test/device",
        "https://evilx.ai/device",
        "https://user@accounts.x.ai/device",
        "https://accounts.x.ai:8443/device",
        "https://accounts.x.ai/device#token",
        "https://accounts.x.ai/device?token=secret-token",
        f"https://accounts.x.ai/device?user_code={GROK_CODE}&user_code={GROK_CODE}",
        "https://auth.openai.com/codex/device",
        r"https://evil.example\.x.ai/device",
        r"https://evil.example\.accounts.x.ai/device",
        "https://evil.example%2F.x.ai/device",
        "https://evil.example%5C.grok.com/device",
    ],
)
def test_a_grok_page_off_its_rules_is_refused(page):
    found = scan_output(get_spec("grok").sign_in, grok_prompt(page=page))
    assert found.prompt is None and found.refused


def test_a_link_without_a_code_is_neither_shown_nor_refused():
    found = scan_output(
        get_spec("codex").sign_in, "See https://example.com/help for help\nhttps://example.com\n"
    )
    assert found.prompt is None and not found.refused


def test_terminal_styling_is_stripped():
    assert terminal_text("\x1b[1mA\x1b[0m\x1b]8;;https://x\x07B\x1b]8;;\x07\x9b2KC\x07") == "ABC"


@pytest.mark.parametrize(
    ("kind", "output", "expected"),
    [
        ("codex", f"error: unexpected argument '--device-auth' found {LEAK}", "too old"),
        ("codex", f"Device code authentication is not enabled {LEAK}", "Turn on device code"),
        ("codex", f"The code expired {LEAK}", "expired"),
        ("codex", f"{LEAK}", "did not finish"),
        ("grok", f"error: unexpected argument '--device-auth' found {LEAK}", "too old"),
        ("grok", f"device-code login is not available {LEAK}", "cannot sign in with a code"),
        ("grok", f"Device code expired. {LEAK}", "expired"),
        ("grok", f"Authorization denied. {LEAK}", "declined"),
        ("grok", f"{LEAK}", "did not finish"),
    ],
)
def test_login_failures_are_sentences_that_never_repeat_the_output(kind, output, expected):
    sentence = get_spec(kind).hooks["login_failure"](output)
    assert isinstance(sentence, str)
    assert expected in sentence
    assert LEAK not in sentence and "--device-auth" not in sentence


def test_a_status_never_shows_its_code_or_page_in_a_repr():
    shown = LoginStatus("codex", "pending", "f1", CODEX_PAGE, CODEX_CODE, 1.0)
    assert CODEX_CODE not in repr(shown) and CODEX_PAGE not in repr(shown)
    assert shown.as_dict() == {
        "kind": "codex",
        "flow_id": "f1",
        "state": "pending",
        "verification_url": CODEX_PAGE,
        "user_code": CODEX_CODE,
        "expires_at": 1,
        "message": "",
    }


def test_rows_helpers_name_the_hosts_and_who_can_sign_out():
    assert device_login.link_hosts("codex") == ["auth.openai.com"]
    assert device_login.link_hosts("grok") == ["x.ai", "grok.com"]
    assert device_login.link_hosts("claude_code") == []
    assert device_login.link_hosts("antigravity") == ["accounts.google.com"]
    assert device_login.can_sign_out("codex") and device_login.can_sign_out("grok")
    assert device_login.can_sign_out("antigravity")
    assert not device_login.can_sign_out("claude_code")
    started = {spec.kind for spec in all_specs() if spec.sign_in.started_by_openalgo}
    assert started == {"codex", "grok", "antigravity", "grok_build"}


def test_codex_sign_in_shows_the_vendor_page_and_code_then_confirms_with_the_cli(engines):
    set_knobs(engines.home, "codex", status="out", login="approve")
    refreshed()
    mark = len(argvs(engines.home, "codex"))

    first = device_login.start("codex")
    assert first.state == "starting" and first.flow_id
    assert first.verification_url is None and first.user_code is None

    shown = until("codex", "pending")
    assert (shown.verification_url, shown.user_code) == (CODEX_PAGE, CODEX_CODE)
    assert shown.flow_id == first.flow_id
    assert shown.expires_at is not None and shown.expires_at > time.time() + 14 * 60
    approve(engines.home, "codex")

    done = finished("codex")
    assert done.state == "signed_in", done
    assert done.verification_url is None and done.user_code is None and done.expires_at is None
    assert calls_since(engines.home, "codex", mark, 3) == [
        STATUS_ARGS["codex"],
        LOGIN,
        STATUS_ARGS["codex"],
    ]
    rows = {row["kind"]: row for row in discovery.engine_rows()["engines"]}
    assert rows["codex"]["signed_in"] is True


@POSIX_GROK
def test_grok_sign_in_with_the_link_that_carries_its_code(engines):
    set_knobs(engines.home, "grok", status="out", login="complete")
    refreshed()
    mark = len(argvs(engines.home, "grok"))

    device_login.start("grok")
    shown = until("grok", "pending")
    assert shown.verification_url == f"{GROK_PAGE}?user_code={GROK_CODE}"
    assert shown.user_code == GROK_CODE
    approve(engines.home, "grok")

    assert finished("grok").state == "signed_in"
    assert calls_since(engines.home, "grok", mark, 4) == [["models"], ["models"], LOGIN, ["models"]]


def test_a_working_sign_in_is_kept_unless_the_trader_starts_over(engines):
    set_knobs(engines.home, "codex", status="in")
    refreshed()

    kept = device_login.start("codex")
    assert finished("codex").state == "signed_in"
    assert "already signed in" in device_login.status("codex").message
    assert LOGIN not in argvs(engines.home, "codex")

    settle()
    mark = len(argvs(engines.home, "codex"))
    again = device_login.start("codex", force=True)
    assert again.flow_id != kept.flow_id
    assert finished("codex").state == "signed_in"
    assert calls_since(engines.home, "codex", mark, 2) == [LOGIN, STATUS_ARGS["codex"]]
    assert argvs(engines.home, "codex").count(LOGIN) == 1


@pytest.mark.parametrize("kind", BOTH_KINDS)
def test_a_page_off_the_allowlist_is_refused_and_never_shown(engines, kind):
    set_knobs(engines.home, CLI[kind], status="out", login="off-allowlist")
    refreshed()
    seen: list[LoginStatus] = []

    def ended() -> bool:
        seen.append(device_login.status(kind))
        return not seen[-1].live

    device_login.start(kind)
    assert wait_until(ended, 60)

    done = device_login.status(kind)
    assert done.state == "failed"
    assert "not one of" in done.message
    assert all(status.verification_url is None and status.user_code is None for status in seen)
    assert process_gone(login_pid(engines.home, CLI[kind]))


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("exit-early", "did not finish"),
        ("old", "too old"),
        pytest.param("declined", "declined", marks=POSIX_GROK),
        ("unconfirmed", "does not report"),
        ("overflow", "more output than expected"),
    ],
)
def test_a_login_that_fails_ends_with_a_sentence_and_no_output(engines, mode, expected):
    kind = "grok" if mode == "declined" else "codex"
    set_knobs(engines.home, CLI[kind], status="out", login=mode)
    refreshed()

    device_login.start(kind)
    done = finished(kind)

    assert done.state == "failed", done
    assert expected in done.message
    assert LEAK not in done.message and "access_token" not in done.message


def test_no_code_in_time_ends_the_login(engines, monkeypatch):
    monkeypatch.setattr(device_login, "PROMPT_TIMEOUT_S", 2.0)
    set_knobs(engines.home, "codex", status="out", login="no-prompt")
    refreshed()

    device_login.start("codex")
    done = finished("codex")

    assert done.state == "failed" and "did not show a sign-in code" in done.message
    assert process_gone(login_pid(engines.home, "codex"))


def test_start_returns_at_once_while_a_slow_cli_is_still_starting(engines):
    set_knobs(engines.home, "codex", status="out", login="slow", sleep=3)
    refreshed()

    began = time.monotonic()
    first = device_login.start("codex")
    assert time.monotonic() - began < 0.5
    assert first.state == "starting"

    shown = until("codex", "pending")
    assert time.monotonic() - began >= 3
    assert shown.user_code == CODEX_CODE
    device_login.cancel("codex")


def test_sign_in_is_single_flight_under_a_barrier(engines):
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    refreshed()
    barrier = threading.Barrier(6)
    flows: list[str | None] = []
    lock = threading.Lock()

    def racer() -> None:
        barrier.wait()
        flow = device_login.start("codex")
        with lock:
            flows.append(flow.flow_id)

    threads = [threading.Thread(target=racer) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert len(flows) == 6 and len(set(flows)) == 1
    until("codex", "pending")
    assert argvs(engines.home, "codex").count(LOGIN) == 1
    assert device_login.cancel("codex").state == "cancelled"


def test_starting_over_replaces_a_running_sign_in_and_stops_its_process(engines):
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    refreshed()

    first = device_login.start("codex")
    until("codex", "pending")
    first_pid = login_pid(engines.home, "codex")

    second = device_login.start("codex", force=True)
    assert second.flow_id != first.flow_id
    assert process_gone(first_pid)
    assert until("codex", "pending").flow_id == second.flow_id
    assert argvs(engines.home, "codex").count(LOGIN) == 2
    assert device_login.cancel("codex").state == "cancelled"


def test_cancel_kills_the_whole_process_tree(engines):
    set_knobs(engines.home, "codex", status="out", login="never-finishes", login_grandchild=True)
    refreshed()

    device_login.start("codex")
    until("codex", "pending")
    pid_file = engines.home / ".oa-fake" / "codex-grandchild.pid"
    assert wait_until(lambda: pid_file.exists() and pid_file.read_text().strip(), 10)
    grandchild = int(pid_file.read_text())
    launcher_pid = device_login._sign_ins["codex"].proc.pid
    fake_pid = login_pid(engines.home, "codex")

    cancelled = device_login.cancel("codex")

    assert cancelled.state == "cancelled" and cancelled.message == device_login.CANCELLED
    assert cancelled.user_code is None and cancelled.verification_url is None
    for pid in (launcher_pid, fake_pid, grandchild):
        assert process_gone(pid), pid
    assert device_login._sign_ins["codex"].proc.returncode is not None


def test_a_code_nobody_enters_expires_and_the_process_is_stopped(engines, monkeypatch):
    monkeypatch.setattr(device_login, "LOGIN_LIFETIME_S", 6.0)
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    refreshed()

    device_login.start("codex")
    until("codex", "pending")
    done = finished("codex", timeout=30)

    assert done.state == "expired" and "expired" in done.message
    assert process_gone(login_pid(engines.home, "codex"))


def test_engines_that_cannot_be_signed_in_from_here_are_refused(engines):
    with pytest.raises(UnknownEngine):
        device_login.start("nope")
    with pytest.raises(UnknownEngine):
        device_login.status("nope")
    with pytest.raises(SignInRefused) as claude:
        device_login.start("claude_code")
    assert claude.value.status_code == 400 and "terminal" in claude.value.sentence
    with pytest.raises(SignInRefused) as claude_out:
        device_login.sign_out("claude_code")
    assert claude_out.value.status_code == 400

    with pytest.raises(SignInRefused) as unchecked:
        device_login.start("codex")
    assert unchecked.value.reason == "not_checked" and unchecked.value.status_code == 409

    assert device_login.status("codex") == LoginStatus("codex")
    assert device_login.cancel("codex").state == "idle"
    assert not calls(engines.home, "codex")


def test_a_missing_cli_is_refused_before_anything_starts(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    device_login.reset_state()
    try:
        refreshed()
        with pytest.raises(SignInRefused) as missing:
            device_login.start("codex")
        assert missing.value.reason == "not_installed"
        assert not calls(iso.home, "codex")
    finally:
        device_login.reset_state()
        settle()


@pytest.mark.parametrize("cli", ["codex", pytest.param("grok", marks=POSIX_GROK)])
def test_an_old_cli_is_refused_before_anything_starts(engines, cli):
    kind, title = {"codex": ("codex", "Codex"), "grok": ("grok", "Grok Build")}[cli]
    set_knobs(engines.home, cli, version="0.100.0" if cli == "codex" else "1.0.10", status="out")
    refreshed()

    with pytest.raises(SignInRefused) as old:
        device_login.start(kind)

    assert old.value.reason == "outdated" and f"Update {title}" in old.value.sentence
    assert LOGIN not in argvs(engines.home, cli)


@pytest.mark.skipif(not IS_WINDOWS, reason="OpenAlgo offers Grok Build on macOS and Linux")
def test_grok_on_windows_is_unavailable_and_never_started(engines):
    set_knobs(engines.home, "grok", status="out", login="happy")
    refreshed()

    with pytest.raises(SignInRefused) as sign_in:
        device_login.start("grok")
    with pytest.raises(SignInRefused) as sign_out:
        device_login.sign_out("grok")

    assert sign_in.value.reason == sign_out.value.reason == "unavailable"
    assert "does not support Grok Build on Windows" in sign_in.value.sentence
    assert calls(engines.home, "grok") == []
    assert engines.foreign == []


@pytest.mark.parametrize("kind", BOTH_KINDS)
def test_sign_out_runs_the_cli_own_sign_out_and_asks_again(engines, kind):
    set_knobs(engines.home, CLI[kind], status="in")
    refreshed()
    mark = len(argvs(engines.home, CLI[kind]))

    result = device_login.sign_out(kind)

    assert result.ok and result.finished and result.signed_in is False, result
    status_args = STATUS_ARGS[kind]
    expected = [status_args, ["logout"], *[status_args] * (2 if kind == "grok" else 1)]
    assert calls_since(engines.home, CLI[kind], mark, len(expected)) == expected
    rows = {row["kind"]: row for row in discovery.engine_rows()["engines"]}
    assert rows[kind]["signed_in"] is False


def test_sign_out_of_a_signed_out_cli_runs_nothing(engines):
    set_knobs(engines.home, "codex", status="out")
    refreshed()

    result = device_login.sign_out("codex")

    assert result.ok and "already signed out" in result.message
    assert ["logout"] not in argvs(engines.home, "codex")


def codex_row() -> tuple[bool, bool | None]:
    """``(refreshing, signed_in)`` for Codex as Agent settings reads them."""
    listing = discovery.engine_rows()
    row = next(row for row in listing["engines"] if row["kind"] == "codex")
    return listing["refreshing"], row["signed_in"]


def test_a_sign_in_found_already_done_refreshes_the_engine_row(engines):
    set_knobs(engines.home, "codex", status="out")
    refreshed()
    assert codex_row() == (False, False)
    set_knobs(engines.home, "codex", status="in")

    device_login.start("codex")
    done = finished("codex")

    assert done.state == "signed_in" and "already signed in" in done.message
    refreshing, signed_in = codex_row()
    assert refreshing or signed_in is True
    settle()
    assert codex_row() == (False, True)
    assert LOGIN not in argvs(engines.home, "codex")


def test_a_sign_out_found_already_done_refreshes_the_engine_row(engines):
    set_knobs(engines.home, "codex", status="in")
    refreshed()
    assert codex_row() == (False, True)
    set_knobs(engines.home, "codex", status="out")

    result = device_login.sign_out("codex")

    assert result.ok and "already signed out" in result.message
    refreshing, signed_in = codex_row()
    assert refreshing or signed_in is False
    settle()
    assert codex_row() == (False, False)
    assert ["logout"] not in argvs(engines.home, "codex")


@pytest.mark.parametrize(
    ("mode", "expected"), [("fails", "could not remove"), ("lies", "still reports")]
)
def test_a_sign_out_that_does_not_take_says_so(engines, mode, expected):
    set_knobs(engines.home, "codex", status="in", logout=mode)
    refreshed()

    result = device_login.sign_out("codex")

    assert not result.ok and expected in result.message
    assert LEAK not in result.message


def test_sign_out_waits_for_a_running_sign_in(engines):
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    refreshed()
    device_login.start("codex")
    until("codex", "pending")

    with pytest.raises(SignInRefused) as busy:
        device_login.sign_out("codex")

    assert busy.value.reason == "busy"
    assert device_login.cancel("codex").state == "cancelled"


def test_a_sign_out_right_after_a_sign_in_ends_waits_for_it_to_stop(monkeypatch, engines):
    set_knobs(engines.home, "codex", status="out", login="happy")
    refreshed()
    stopping = threading.Event()
    release = threading.Event()
    close_pipes = procs.close_pipes

    def slow_to_stop(proc):
        if device_login.status("codex").state == "signed_in" and not stopping.is_set():
            stopping.set()
            release.wait(10)
        close_pipes(proc)

    monkeypatch.setattr(procs, "close_pipes", slow_to_stop)
    device_login.start("codex")
    assert stopping.wait(30)
    assert device_login.status("codex").state == "signed_in"
    threading.Timer(0.5, release.set).start()

    assert device_login.sign_out("codex").ok


def test_no_env_key_reaches_a_login_logout_or_status_child(monkeypatch, engines):
    forbidden = sample_env_names() | set(PROVIDER_KEYS)
    for spec in all_specs():
        forbidden |= set(spec.keep_out_env)
    for name in forbidden:
        monkeypatch.setenv(name, f"leak-{name}")
    for kind in FLOW_KINDS:
        set_knobs(engines.home, CLI[kind], status="out", login="happy")
    refreshed()

    for kind in FLOW_KINDS:
        device_login.start(kind)
        assert finished(kind).state == "signed_in", device_login.status(kind)
        assert device_login.sign_out(kind).ok
    settle()

    scratch = os.path.normcase(str(engines.scratch.resolve()))
    forbidden_upper = {name.upper() for name in forbidden}
    for cli in FLOW_KINDS:
        seen = calls(engines.home, cli)
        purposes = {tuple(call["argv"]) for call in seen}
        assert tuple(LOGIN) in purposes and ("logout",) in purposes
        for call in seen:
            assert not forbidden_upper & {name.upper() for name in call["env_names"]}, call["argv"]
            if call["argv"] in (LOGIN, ["logout"]):
                cwd = os.path.normcase(str(Path(call["cwd"]).resolve()))
                assert cwd.startswith(scratch) and f"login-{cli}" in cwd, cwd


def test_no_code_page_or_cli_output_reaches_a_log(engines, caplog):
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="services.agent.engines")
    set_knobs(engines.home, "codex", status="out", login="approve")
    set_knobs(engines.home, "grok", status="out", login="complete")
    refreshed()

    for kind in FLOW_KINDS:
        device_login.start(kind)
        until(kind, "pending")
        approve(engines.home, CLI[kind])
        assert finished(kind).state == "signed_in"
    set_knobs(engines.home, "codex", status="out", login="exit-early")
    device_login.start("codex", force=True)
    assert finished("codex").state == "failed"
    set_knobs(engines.home, "codex", status="out", login="off-allowlist")
    device_login.start("codex", force=True)
    assert finished("codex").state == "failed"
    settle()

    texts = []
    for record in caplog.records:
        texts.append(record.getMessage())
        if record.exc_text:
            texts.append(record.exc_text)
    logged = "\n".join(texts)
    assert "Starting Codex's own sign-in" in logged
    for secret in (CODEX_CODE, GROK_CODE, "user_code", "accounts.x.ai", LEAK, "evil.example"):
        assert secret not in logged, secret

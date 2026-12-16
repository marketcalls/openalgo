"""Each engine shows the models it can run: Codex lists them itself for the
signed-in account, Claude Code and Grok Build show OpenAlgo's list, and a CLI
that fails to answer reads as a sentence, never as an empty list.

HOME, PATH and the scratch root are the test's own; the CLIs are the offline
fakes in ``test/fixtures/engines``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from agent_engines_harness import calls, isolate, set_knobs, wait_until

from services.agent.engines import discovery, models, procs
from services.agent.engines.jsonrpc import Channel, ChannelClosed, RpcError
from services.agent.engines.models import parse_codex_models, parse_session_models
from services.agent.engines.spec import EngineModel, ModelList, get_spec

CODEX_MODELS = (
    EngineModel("gpt-6-luna", "GPT-6-Luna"),
    EngineModel("gpt-5.6-luna", "GPT-5.6-Luna"),
)


@pytest.fixture
def engines(monkeypatch, tmp_path):
    return isolate(monkeypatch, tmp_path)


def probe(kind, **kwargs):
    dirs = discovery.build_search_path(login_shell=False)
    return discovery.probe_engine(get_spec(kind), dirs=dirs, **kwargs)


def app_server_calls(home):
    return [call for call in calls(home, "codex") if call["argv"][:1] == ["app-server"]]


def rpc_log(home) -> list[dict]:
    path = Path(home) / ".oa-fake" / "codex-rpc.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.mark.parametrize("kind", ["claude_code", "grok"])
def test_an_engine_that_cannot_list_models_shows_openalgos_list(engines, kind):
    state = probe(kind)

    assert state.models is not None
    assert state.models.source == "openalgo"
    assert state.models.options == get_spec(kind).models.listed
    assert state.models.default is None
    cli = "claude" if kind == "claude_code" else "grok"
    assert all(call["argv"][:1] != ["app-server"] for call in calls(engines.home, cli))


def test_codex_lists_its_models_for_the_signed_in_account(engines):
    state = probe("codex")

    assert state.models is not None
    assert state.models.source == "cli"
    assert state.models.options == CODEX_MODELS
    assert state.models.default == "gpt-6-luna"
    assert state.models.note is None
    (call,) = app_server_calls(engines.home)
    assert call["argv"][:2] == ["app-server", "-c"]
    assert call["argv"][2].replace('"', "") == "model_provider=openai"
    methods = [
        (m.get("method"), (m.get("params") or {}).get("cursor")) for m in rpc_log(engines.home)
    ]
    assert methods == [
        ("initialize", None),
        ("initialized", None),
        ("model/list", None),
        ("model/list", "page-2"),
    ]


def test_a_signed_out_codex_is_not_asked_and_says_to_sign_in(engines):
    set_knobs(engines.home, "codex", status="out")
    state = probe("codex")

    assert state.models is not None and state.models.source is None
    assert state.models.note == "Sign in to Codex to see its models."
    assert app_server_calls(engines.home) == []


def test_codex_is_not_asked_while_its_sign_in_is_unknown(engines):
    set_knobs(engines.home, "codex", status="malformed")
    state = probe("codex")

    assert state.models is not None and state.models.source is None
    assert "reports its sign-in" in state.models.note
    assert app_server_calls(engines.home) == []


def test_an_outdated_codex_is_not_asked_for_models(engines):
    set_knobs(engines.home, "codex", version="0.100.0")
    state = probe("codex")

    assert state.outdated and state.models is not None and state.models.source is None
    assert state.models.note == "Update Codex to see its models."
    assert app_server_calls(engines.home) == []


def test_a_model_list_takes_one_source():
    with pytest.raises(ValueError):
        ModelList(listed=(EngineModel("a", "A"),), live_args=("app-server",))


def test_a_kept_list_is_reused_until_a_fresh_one_is_asked_for(engines):
    first = probe("codex")
    second = probe("codex")
    assert first.models == second.models
    assert len(app_server_calls(engines.home)) == 1

    third = probe("codex", fresh_models=True)
    assert third.models == first.models
    assert len(app_server_calls(engines.home)) == 2


def test_a_kept_list_is_not_given_for_another_profile_of_the_same_program(monkeypatch, tmp_path):
    first = get_spec("opencode").at_version("1.19.6")
    second = get_spec("opencode").at_version("2.5.1")
    asked: list[str] = []

    def read(spec, argv, *, env, cwd):
        asked.append(spec.min_version)
        listed = (EngineModel(f"opencode/{spec.min_version}", "A model"),)
        return models.EngineModels("cli", listed, answered=True)

    monkeypatch.setattr(models, "_read_live", read)
    models.forget()
    try:
        for spec in (first, first, second):
            models.engine_models(spec, ["opencode"], signed_in=True, env={}, cwd=tmp_path)
        known = [model.id for model in models.known_models(second)]
    finally:
        models.forget()

    assert asked == [first.min_version, second.min_version]
    assert known == [f"opencode/{second.min_version}"]


@pytest.mark.parametrize(
    ("mode", "note"),
    [
        ("error", "Codex did not list its models. Check again in a moment."),
        ("exit", "Codex did not list its models. Check again in a moment."),
        ("empty", "Codex listed no models for this account."),
    ],
)
def test_a_failed_listing_reads_as_a_sentence(engines, mode, note):
    set_knobs(engines.home, "codex", models=mode)
    state = probe("codex")

    assert state.models is not None and state.models.source is None
    assert state.models.options == ()
    assert state.models.note == note


def test_a_listing_that_never_answers_is_stopped_at_the_limit(monkeypatch, engines):
    psutil = pytest.importorskip("psutil")
    monkeypatch.setattr(models, "MODELS_TIMEOUT_S", 2.0)
    set_knobs(engines.home, "codex", models="hang")
    state = probe("codex")

    assert state.models is not None and state.models.source is None
    assert state.models.note.startswith("Codex took longer than 2 seconds to list its models.")
    (call,) = app_server_calls(engines.home)
    assert wait_until(lambda: not psutil.pid_exists(call["pid"]), timeout=15)


def test_lines_that_are_not_an_answer_are_skipped_and_a_request_is_refused(engines):
    set_knobs(engines.home, "codex", models="noise")
    state = probe("codex")

    assert state.models is not None and state.models.options == CODEX_MODELS
    refusals = [m for m in rpc_log(engines.home) if m.get("id") == "server-1"]
    assert refusals == [
        {
            "jsonrpc": "2.0",
            "id": "server-1",
            "error": {"code": -32601, "message": "Method not found"},
        }
    ]


def test_a_cursor_that_repeats_ends_the_listing(engines):
    set_knobs(engines.home, "codex", models="loop")
    state = probe("codex")

    assert state.models is not None and state.models.options == CODEX_MODELS[:1]
    pages = [m for m in rpc_log(engines.home) if m.get("method") == "model/list"]
    assert len(pages) == 2


def test_engine_rows_carry_each_engines_models(engines):
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.engine_rows()["refreshing"], timeout=60)
    rows = {row["kind"]: row for row in discovery.engine_rows()["engines"]}

    assert rows["codex"]["models"] == {
        "source": "cli",
        "default": "gpt-6-luna",
        "options": [{"id": m.id, "label": m.label} for m in CODEX_MODELS],
        "note": None,
    }
    assert rows["claude_code"]["models"]["source"] == "openalgo"
    assert {"id": "claude-opus-5-5", "label": "Claude Opus 5.5"} in rows["claude_code"]["models"][
        "options"
    ]


def test_only_visible_models_with_a_plain_id_are_kept():
    rows = [
        {"id": "gpt-a", "displayName": "GPT A", "isDefault": False},
        {"id": "gpt-hidden", "displayName": "Hidden", "hidden": True},
        {"id": "gpt-a", "displayName": "GPT A again"},
        {"id": "has space", "displayName": "Bad"},
        {"id": "-dash-first", "displayName": "Bad"},
        {"id": "x" * 129, "displayName": "Too long"},
        {"id": 7, "displayName": "Not text"},
        "not a row",
        {"id": "gpt-b", "displayName": "GPT\u202eB", "isDefault": True},
        {"id": "gpt-c", "displayName": "C" * 81},
        {"id": "gpt-d", "isDefault": True},
        {"id": "gpt-e", "displayName": "GPT⁦E⁩"},
    ]

    options, default = parse_codex_models(rows)

    assert options == (
        EngineModel("gpt-a", "GPT A"),
        EngineModel("gpt-b", "gpt-b"),
        EngineModel("gpt-c", "gpt-c"),
        EngineModel("gpt-d", "gpt-d"),
        EngineModel("gpt-e", "gpt-e"),
    )
    assert default == "gpt-b"


def test_with_no_default_flag_the_program_keeps_its_own():
    options, default = parse_codex_models([{"id": "gpt-a", "displayName": "GPT A"}])

    assert options == (EngineModel("gpt-a", "GPT A"),)
    assert default is None


def python_child(tmp_path, script: str):
    env = {name: os.environ[name] for name in ("SYSTEMROOT", "PATH") if name in os.environ}
    return procs.spawn(
        [sys.executable, "-c", script],
        env=env,
        cwd=tmp_path,
        purpose="path_probe",
        stdio=procs.Stdio(stdin=procs.PIPE, stdout=procs.PIPE, stderr=procs.DEVNULL),
    )


def deadline(seconds: float) -> float:
    return time.monotonic() + seconds


ECHO_ERROR = (
    "import json, sys\n"
    "for line in sys.stdin:\n"
    "    m = json.loads(line)\n"
    "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'error': {'code': -32000}}), flush=True)\n"
)


def test_an_error_answer_raises_with_its_code_only(tmp_path):
    proc = python_child(tmp_path, ECHO_ERROR)
    try:
        with pytest.raises(RpcError) as raised:
            Channel(proc, output_cap=4096).request("model/list", {}, deadline=deadline(30))
        assert raised.value.code == -32000
    finally:
        procs.kill_tree(proc)
        procs.close_pipes(proc)


def test_a_child_that_exits_closes_the_channel(tmp_path):
    proc = python_child(tmp_path, "import sys; sys.stdin.readline()")
    try:
        with pytest.raises(ChannelClosed):
            Channel(proc, output_cap=4096).request("initialize", {}, deadline=deadline(30))
    finally:
        procs.kill_tree(proc)
        procs.close_pipes(proc)


def test_a_child_that_writes_past_the_cap_closes_the_channel(tmp_path):
    flood = "import sys\nwhile True:\n    sys.stdout.write('{}' * 4096 + '\\n')\n"
    proc = python_child(tmp_path, flood)
    try:
        with pytest.raises(ChannelClosed):
            Channel(proc, output_cap=64 * 1024).request("initialize", {}, deadline=deadline(30))
    finally:
        procs.kill_tree(proc)
        procs.close_pipes(proc)


def test_a_silent_child_times_out(tmp_path):
    proc = python_child(tmp_path, "import time; time.sleep(60)")
    try:
        with pytest.raises(TimeoutError):
            Channel(proc, output_cap=4096).request("initialize", {}, deadline=deadline(0.5))
    finally:
        procs.kill_tree(proc)
        procs.close_pipes(proc)


AGY_SELECT = [
    {"value": "gemini-3-flash", "name": "Gemini 3 Flash", "description": "Fast answers"},
    {"value": "gemini-3-pro", "name": "Gemini 3 Pro"},
    {"value": "claude-sonnet-4-6", "name": "Claude Sonnet 4.6 (Thinking)"},
]


def agy_options(current: str, entries: object, levels: tuple[str, ...] = ()) -> list[dict]:
    """``configOptions`` shaped as agy 1.5.31 answers ``session/new``: the model, the
    current model's thinking levels when it has some, then the mode."""
    options: list[dict] = [
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": current,
            "options": entries,
        }
    ]
    if levels:
        options.append(
            {
                "id": "thought_level",
                "name": "Thinking Level",
                "category": "thought_level",
                "type": "select",
                "currentValue": levels[-1],
                "options": [
                    {"value": level, "name": level.title(), "description": ""} for level in levels
                ],
            }
        )
    options.append(
        {
            "id": "mode",
            "name": "Mode",
            "category": "mode",
            "type": "select",
            "currentValue": "default",
            "options": [{"value": "default", "name": "Default"}],
        }
    )
    return options


class TestSessionModels:
    """An ACP session's ``configOptions`` read as its engine's models."""

    def test_a_flat_select_lists_each_model_by_its_name_in_order(self):
        options = agy_options("gemini-3-pro", AGY_SELECT, ("low", "high"))

        listed, default = parse_session_models(options, "model", "thought_level")

        assert listed == (
            EngineModel("gemini-3-flash", "Gemini 3 Flash"),
            EngineModel("gemini-3-pro", "Gemini 3 Pro", levels=("low", "high")),
            EngineModel("claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)"),
        )
        assert default == "gemini-3-pro"

    def test_a_grouped_select_is_read_through_its_groups(self):
        grouped = [
            {"group": "google", "name": "Google", "options": AGY_SELECT[:2]},
            {"group": "anthropic", "name": "Anthropic", "options": AGY_SELECT[2:]},
        ]

        listed, default = parse_session_models(
            agy_options("claude-sonnet-4-6", grouped, ("none", "high")), "model", "thought_level"
        )

        assert [(model.id, model.label) for model in listed] == [
            (entry["value"], entry["name"]) for entry in AGY_SELECT
        ]
        assert [model.levels for model in listed] == [(), (), ("none", "high")]
        assert default == "claude-sonnet-4-6"

    def test_an_unusable_entry_is_skipped_and_a_nameless_one_shown_by_its_id(self):
        entries = [
            {"value": "gemini-3-flash"},
            {"value": "gemini-3-flash", "name": "Again"},
            {"value": " spaced", "name": "Bad"},
            {"value": 7, "name": "Seven"},
            "gemini-3-ultra",
            {"value": "gemini-3-pro", "name": "   "},
        ]

        listed, default = parse_session_models(agy_options("gone", entries), "model")

        assert listed == (
            EngineModel("gemini-3-flash", "gemini-3-flash"),
            EngineModel("gemini-3-pro", "gemini-3-pro"),
        )
        assert default is None

    @pytest.mark.parametrize(
        "options",
        [None, [], "configOptions", agy_options("default", AGY_SELECT)[1:]],
        ids=["none", "empty", "not a list", "no model select"],
    )
    def test_a_session_without_its_model_select_lists_nothing(self, options):
        assert parse_session_models(options, "model", "thought_level") == ((), None)

    def test_an_engine_that_names_no_level_option_lists_no_levels(self):
        options = agy_options("gemini-3-pro", AGY_SELECT, ("low", "high"))

        listed, _default = parse_session_models(options, "model")

        assert all(model.levels == () for model in listed)

"""Per-card environment overrides for hosted Python strategies (#2730)."""

import json
import os
from io import BytesIO
from unittest.mock import Mock

import pytest
from flask import Flask, session

from utils.strategy_parameters import validate_parameters


@pytest.fixture
def host(offline, tmp_path, monkeypatch):
    """Real Flask routes and config file, with no scheduler, broker or child process."""
    from blueprints import python_strategy as ps
    from database import auth_db

    monkeypatch.setattr(ps, "CONFIG_FILE", tmp_path / "strategy_configs.json")
    monkeypatch.setattr(ps, "STRATEGIES_DIR", tmp_path / "scripts")
    monkeypatch.setattr(ps, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(ps, "STRATEGY_CONFIGS", {})
    monkeypatch.setattr(ps, "RUNNING_STRATEGIES", {})
    monkeypatch.setattr(ps, "DELETING_STRATEGIES", set())
    monkeypatch.setattr(ps, "_CONFIG_GENERATION", 0)
    monkeypatch.setattr(ps, "_PERSISTED_GENERATION", 0)
    monkeypatch.setattr(ps, "schedule_strategy", Mock())
    monkeypatch.setattr(ps, "get_schedule_status", lambda cfg: ("scheduled", "Scheduled"))
    monkeypatch.setattr(ps, "is_trading_day_enforcement_enabled", lambda: False)
    monkeypatch.setattr(ps, "check_master_contract_ready", lambda: (True, "Ready"))
    monkeypatch.setattr(ps, "broadcast_status_update", Mock())
    monkeypatch.setattr(ps, "cleanup_dead_processes", Mock())
    monkeypatch.setattr(ps.subprocess, "Popen", Mock(return_value=Mock(pid=12345)))
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda user: "mock-key")
    monkeypatch.setattr("utils.session.is_session_valid", lambda: bool(session.get("user")))

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="test-only")
    app.register_blueprint(ps.python_strategy_bp)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "owner"
    return ps, client


def _upload(client, **fields):
    return client.post(
        "/python/new",
        data={"strategy_file": (BytesIO(b"# inert"), "same.py"), "exchange": "CRYPTO", **fields},
    )


def _card(client, parameters):
    response = _upload(client, parameters=json.dumps(parameters))
    assert response.status_code == 200
    return response.get_json()["data"]["strategy_id"]


def test_manual_and_scheduled_starts_isolate_two_copies_of_one_script(host, monkeypatch):
    ps, client = host
    monkeypatch.setenv("LOT_SIZE", "10")
    monkeypatch.delenv("ONLY_FIRST", raising=False)
    # Both uploads have the same timestamp as well as the same file name.
    monkeypatch.setattr(ps, "get_ist_time", Mock(return_value=ps.get_ist_time()))
    first = _card(client, {"LOT_SIZE": "25", "ONLY_FIRST": " a=b $HOME "})
    second = _card(client, {"LOT_SIZE": "50"})
    assert first != second
    ps.load_configs()
    assert ps.start_strategy_process(first)[0]
    ps.scheduled_start_strategy(second)
    a, b = [call.kwargs["env"] for call in ps.subprocess.Popen.call_args_list]
    assert a["STRATEGY_ID"] == first and b["STRATEGY_ID"] == second
    assert a["LOT_SIZE"] == "25" and b["LOT_SIZE"] == "50"
    assert a["ONLY_FIRST"] == " a=b $HOME " and "ONLY_FIRST" not in b
    assert a["OPENALGO_API_KEY"] == b["OPENALGO_API_KEY"] == "mock-key"
    assert os.environ["LOT_SIZE"] == "10" and "ONLY_FIRST" not in os.environ


def test_edits_and_removals_take_effect_only_on_next_start(host, monkeypatch):
    ps, client = host
    monkeypatch.setenv("SYMBOL", "inherited")
    sid = _card(client, {"SYMBOL": "one"})
    url = f"/python/env/{sid}"
    for expected, replacement in [("one", {"SYMBOL": "two"}), ("two", {}), ("inherited", {})]:
        assert ps.start_strategy_process(sid)[0]
        env = ps.subprocess.Popen.call_args.kwargs["env"]
        assert client.post(url, json={"parameters": replacement}).status_code == 200
        assert env["SYMBOL"] == expected
        assert client.get(url).get_json() == {"parameters": replacement}
        ps.RUNNING_STRATEGIES.pop(sid)
        ps.load_configs()
    assert ps.subprocess.Popen.call_count == 3
    assert os.environ["SYMBOL"] == "inherited"


def test_legacy_cards_inherit_and_only_the_editor_returns_values(host, monkeypatch):
    ps, client = host
    monkeypatch.setenv("INHERITED", "parent-only")
    sid = _upload(client).get_json()["data"]["strategy_id"]
    ps.STRATEGY_CONFIGS[sid].pop("parameters")
    url = f"/python/env/{sid}"
    assert client.get(url).get_json() == {"parameters": {}}
    assert ps.start_strategy_process(sid)[0]
    assert ps.subprocess.Popen.call_args.kwargs["env"]["INHERITED"] == "parent-only"
    values = {"LABEL": "card-only", "OPTIONAL": ""}
    assert client.post(url, json={"parameters": values}).status_code == 200
    response = client.get(url)
    assert response.cache_control.no_store
    assert response.get_json() == {"parameters": values}
    for path in ["/python/api/strategies", f"/python/api/strategy/{sid}"]:
        response = client.get(path)
        assert response.status_code == 200
        assert b"card-only" not in response.data and b"parent-only" not in response.data
        assert b"parameter_count" in response.data


def test_malformed_saved_values_block_launch_without_breaking_other_cards(host):
    ps, client = host
    sid = _card(client, {})
    other = _card(client, {"SYMBOL": "ok"})
    ps.STRATEGY_CONFIGS[sid]["parameters"] = None
    assert client.get(f"/python/env/{sid}").status_code == 422
    assert not ps.start_strategy_process(sid)[0]
    ps.subprocess.Popen.assert_not_called()
    cards = client.get("/python/api/strategies").get_json()["strategies"]
    assert {card["id"]: card["parameter_count"] for card in cards} == {sid: 0, other: 1}
    assert client.get(f"/python/env/{other}").get_json() == {"parameters": {"SYMBOL": "ok"}}


def test_editing_an_ownerless_legacy_card_does_not_assign_it_broker_credentials(host):
    ps, client = host
    sid = _card(client, {})
    ps.STRATEGY_CONFIGS[sid].pop("user_id")
    before = ps.STRATEGY_CONFIGS[sid].copy()
    values = {"LABEL": "updated"}
    response = client.post(f"/python/env/{sid}", json={"parameters": values, "user_id": "other"})
    assert response.status_code == 200
    ps.load_configs()
    assert ps.STRATEGY_CONFIGS[sid] == {**before, "parameters": values}


def test_only_the_signed_in_owner_can_read_or_write(host):
    ps, client = host
    sid = _card(client, {"LABEL": "original"})
    url = f"/python/env/{sid}"
    assert client.get("/python/env/unknown").status_code == 404
    with client.session_transaction() as sess:
        sess["user"] = "other"
    assert client.get(url).status_code == 403
    assert client.post(url, json={"parameters": {}, "user_id": "owner"}).status_code == 403
    with client.session_transaction() as sess:
        sess.clear()
    assert client.get(url, headers={"Accept": "application/json"}).status_code == 401
    assert client.post(url, json={"parameters": {}}).status_code == 401
    assert ps.STRATEGY_CONFIGS[sid]["parameters"] == {"LABEL": "original"}


@pytest.mark.parametrize(
    "name",
    [
        "OPENALGO_API_KEY",
        "openalgo_host",
        "OPENALGO_STRATEGY_MEM_MB",
        "STRATEGY_ID",
        "STRATEGY_NAME",
        "HOST_SERVER",
        "WEBSOCKET_URL",
        "PATH",
        "PYTHONPATH",
        "LD_PRELOAD",
    ],
)
def test_reserved_names_rejected_on_upload_edit_and_launch(host, name):
    ps, client = host
    invalid = {name: "never-echo-this"}
    response = _upload(client, parameters=json.dumps(invalid))
    assert response.status_code == 400
    assert b"never-echo-this" not in response.data
    assert not ps.STRATEGY_CONFIGS
    assert not ps.STRATEGIES_DIR.exists()
    sid = _card(client, {"LABEL": "valid"})
    response = client.post(f"/python/env/{sid}", json={"parameters": invalid})
    assert response.status_code == 400
    assert ps.STRATEGY_CONFIGS[sid]["parameters"] == {"LABEL": "valid"}
    ps.STRATEGY_CONFIGS[sid]["parameters"] = invalid
    assert not ps.start_strategy_process(sid)[0]
    ps.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        {"a": 5},
        {"A": "", "a": ""},
        {"": "x"},
        {"9START": "x"},
        {"A=B": "c"},
        {"a" * 65: ""},
        {"A": "a\x00b"},
        {"A": "a\nb"},
        {"A": "\ud800"},
        {"A": "a" * 16384},
        {f"K{i}": "" for i in range(65)},
    ],
)
def test_invalid_parameters_are_rejected(invalid):
    with pytest.raises(ValueError):
        validate_parameters(invalid)


def test_bad_requests_and_failed_writes_keep_previous_settings(host, monkeypatch):
    ps, client = host
    assert _upload(client, parameters="not json").status_code == 400
    sid = _card(client, {"SYMBOL": "original"})
    url = f"/python/env/{sid}"
    assert client.post(url, json={}).status_code == 400
    assert client.post(url, json={"parameters": None}).status_code == 400
    ps.DELETING_STRATEGIES.add(sid)
    assert client.post(url, json={"parameters": {}}).status_code == 409
    ps.DELETING_STRATEGIES.clear()
    monkeypatch.setattr(ps, "save_configs", lambda: False)
    assert client.post(url, json={"parameters": {}}).status_code == 500
    assert client.get(url).get_json() == {"parameters": {"SYMBOL": "original"}}
    assert _upload(client).status_code == 500
    assert list(ps.STRATEGY_CONFIGS) == [sid]
    assert list(ps.STRATEGIES_DIR.iterdir()) == [ps.STRATEGIES_DIR / f"{sid}.py"]
    ps.schedule_strategy.assert_called_once()

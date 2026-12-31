"""Device sign-in: the switches, the first-party clients and the scope catalogue.

Design: docs/prd/device-auth.md, "Configuration", "Clients" and "Scopes". The
switches are the admin's (Admin, Device sign-in), stored in the database; the
storage itself is tested in test_device_auth_settings.py.
"""

from pathlib import Path

import pytest

from test.test_device_auth_db import bind_device_db, store_device_settings
from utils import device_auth
from utils.device_auth import clients, scopes

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _nothing_stored(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY_PEPPER", "p" * 64)
    engine, session = bind_device_db(monkeypatch, tmp_path)
    device_auth._reset_preparation_for_tests()
    yield
    device_auth._reset_preparation_for_tests()
    session.remove()
    engine.dispose()


# --- switches -----------------------------------------------------------------


def test_nothing_stored_is_off_with_trading_allowed():
    assert device_auth.device_auth_enabled() is False
    assert device_auth.device_write_enabled() is True
    assert device_auth.device_auth_ready() == (False, "turned_off")


def test_the_switches_are_the_stored_settings():
    store_device_settings(enabled=True)
    assert device_auth.device_auth_enabled() is True
    assert device_auth.device_write_enabled() is True
    store_device_settings(write_enabled=False)
    assert device_auth.device_write_enabled() is False
    store_device_settings(enabled=False, write_enabled=True)
    assert device_auth.device_auth_enabled() is False
    assert device_auth.device_write_enabled() is True


def test_ready_when_on_with_a_long_pepper():
    store_device_settings(enabled=True)
    assert device_auth.device_auth_ready() == (True, None)


def test_turned_off_wins_over_everything(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    device_auth.mark_not_prepared()
    assert device_auth.device_auth_ready() == (False, "turned_off")


@pytest.mark.parametrize("pepper", ["", "x" * 31])
def test_short_pepper_is_server_not_ready(monkeypatch, pepper):
    store_device_settings(enabled=True)
    monkeypatch.setenv("API_KEY_PEPPER", pepper)
    assert device_auth.device_auth_ready() == (False, "server_not_ready")


def test_missing_pepper_is_server_not_ready(monkeypatch):
    store_device_settings(enabled=True)
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    assert device_auth.device_auth_ready() == (False, "server_not_ready")


def test_a_failed_preparation_is_not_ready_until_one_succeeds():
    store_device_settings(enabled=True)
    device_auth.mark_not_prepared()
    assert device_auth.preparation_failed() is True
    assert device_auth.device_auth_ready() == (False, "server_not_ready")
    device_auth.mark_prepared()
    assert device_auth.device_auth_ready() == (True, None)


# --- scope catalogue ----------------------------------------------------------


def test_the_mcp_scopes_keep_their_names_and_charts_is_device_sign_ins_own():
    from utils import mcp_tool_registry as mcp

    assert scopes.grantable_names() == [
        mcp.SCOPE_READ_MARKET,
        mcp.SCOPE_READ_ACCOUNT,
        mcp.SCOPE_WRITE_ORDERS,
        "read:charts",
    ]
    # Charts is a device permission only: Remote MCP has no such scope.
    registry = Path(ROOT / "utils" / "mcp_tool_registry.py").read_text(encoding="utf-8")
    assert "read:charts" not in registry


def test_catalogue_entries_and_default_ticks():
    by_name = {s.name: s for s in scopes.SCOPES}
    assert list(by_name) == [
        "read:market",
        "read:account",
        "write:orders",
        "read:charts",
        "write:charts",
    ]
    assert by_name["read:market"].label == "Market data"
    assert by_name["read:account"].label == "Account"
    assert by_name["write:orders"].label == "Trading"
    assert by_name["read:charts"].label == "Charts"
    assert by_name["write:charts"].label == "Change charts"
    assert by_name["write:orders"].default_ticked is False
    assert by_name["read:market"].default_ticked is True
    assert by_name["read:account"].default_ticked is True
    for s in scopes.SCOPES:
        assert s.description
    # Charts is grantable and ticked on the approval page; Change charts stays reserved.
    assert by_name["read:charts"].grantable is True
    assert by_name["read:charts"].default_ticked is True
    assert scopes.is_grantable("read:charts") is True
    assert by_name["write:charts"].grantable is False
    assert scopes.is_grantable("write:charts") is False


def test_reserved_names():
    assert scopes.reserved_names() == ["write:charts"]


def test_writes_off_drops_trading_from_grantable_and_refuses_it():
    store_device_settings(write_enabled=False)
    assert scopes.grantable_names() == ["read:market", "read:account", "read:charts"]
    with pytest.raises(scopes.InvalidScope):
        scopes.parse_requested("read:market write:orders", ["read:market"])


@pytest.mark.parametrize(
    "raw", ["write:charts", "read:market write:charts", "read:charts write:charts"]
)
def test_reserved_scopes_are_refused(raw):
    with pytest.raises(scopes.InvalidScope):
        scopes.parse_requested(raw, ["read:market"])


def test_charts_can_be_asked_for_alone_or_with_others():
    assert scopes.parse_requested("read:charts", ["read:market"]) == ["read:charts"]
    assert scopes.parse_requested("read:charts read:market", []) == ["read:market", "read:charts"]


@pytest.mark.parametrize(
    "raw", ["admin", "read:market admin", "READ:MARKET", "read:market,read:account"]
)
def test_unknown_scopes_are_refused(raw):
    with pytest.raises(scopes.InvalidScope):
        scopes.parse_requested(raw, ["read:market"])


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_request_gets_the_defaults(raw):
    default = ["read:market", "read:account", "write:orders"]
    assert scopes.parse_requested(raw, default) == default


def test_defaults_drop_trading_when_writes_are_off():
    store_device_settings(write_enabled=False)
    default = ["read:market", "read:account", "write:orders"]
    assert scopes.parse_requested(None, default) == ["read:market", "read:account"]


def test_parse_dedupes_and_keeps_catalogue_order():
    got = scopes.parse_requested("write:orders read:market  read:market", [])
    assert got == ["read:market", "write:orders"]


# --- clients ------------------------------------------------------------------


def test_first_party_clients():
    assert set(clients.FIRST_PARTY_CLIENTS) == {"openalgo-mobile", "openalgo-tv"}
    mobile = clients.get_client("openalgo-mobile")
    tv = clients.get_client("openalgo-tv")
    assert mobile.display_name == "OpenAlgo Mobile"
    assert tv.display_name == "OpenAlgo TV"
    assert mobile.default_scopes == ("read:market", "read:account", "write:orders", "read:charts")
    assert tv.default_scopes == ("read:market", "read:account", "read:charts")
    assert clients.get_client("openalgo-desktop") is None
    assert clients.get_client("") is None
    assert clients.get_client(None) is None


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Pixel 8 (2)", "Pixel 8 (2)"),
        ("  Pixel 8  ", "Pixel 8"),
        ("Sam's TV-1_a.b", "Sam's TV-1_a.b"),
        ("A" * 60, "A" * 40),
        # Cyrillic "і" looks like a Latin "i".
        ("Pіxel 8", "OpenAlgo Mobile"),
        ("Pixel \U0001f600", "OpenAlgo Mobile"),
        ("Pixel\x008", "OpenAlgo Mobile"),
        ("Pixel\x1b[31m", "OpenAlgo Mobile"),
        ("Pixel<script>", "OpenAlgo Mobile"),
        ("     ", "OpenAlgo Mobile"),
        ("", "OpenAlgo Mobile"),
        (None, "OpenAlgo Mobile"),
    ],
)
def test_clean_device_name(raw, expected):
    mobile = clients.get_client("openalgo-mobile")
    assert clients.clean_device_name(raw, mobile) == expected


def test_clean_device_name_never_ends_in_a_space_after_the_cap():
    mobile = clients.get_client("openalgo-mobile")
    name = "B" * 39 + " C"
    assert clients.clean_device_name(name, mobile) == "B" * 39


# --- .sample.env --------------------------------------------------------------


def test_sample_env_carries_no_device_sign_in_setting():
    # The admin sets them on Admin, Device sign-in (owner decision 2026-11-29).
    text = (ROOT / ".sample.env").read_text(encoding="utf-8")
    assert "DEVICE_AUTH_" not in text

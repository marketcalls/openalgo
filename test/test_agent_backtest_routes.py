"""A kept backtest's tearsheet and trades are served to the trader who ran it, and to no one else."""

from __future__ import annotations

from pathlib import Path

import pytest
from agent_engines_harness import signed_in
from flask import Blueprint, Flask

from limiter import limiter
from services.agent.backtest import card, store

ALICE = "alice"
BOB = "bob"
PAGE = b"<!doctype html><title>Tearsheet</title><script>draw()</script>"
CSV = b"symbol,net_pnl\nSBIN,1200.5\n"


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rollover_half_a_day_away: None) -> str:
    monkeypatch.setattr(store, "ROOT", tmp_path / "agent_backtests")
    monkeypatch.setattr(limiter, "enabled", False)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / store.TEARSHEET_FILE).write_bytes(PAGE)
    (outputs / store.TRADES_FILE).write_bytes(CSV)
    return store.save(ALICE, outputs, code="x = 1", settings={}, result={"status": "ok"})


def app() -> Flask:
    from blueprints.agent_backtests import agent_backtests_bp

    made = Flask(__name__)
    made.config.update(TESTING=True, SECRET_KEY="agent-backtest-tests")
    made.register_blueprint(agent_backtests_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    made.register_blueprint(auth_stub)
    return made


def test_the_owner_gets_the_tearsheet_as_a_sandboxed_page(kept: str) -> None:
    answer = signed_in(app(), ALICE).get(card.url(kept, "tearsheet"))

    assert answer.status_code == 200 and answer.data == PAGE
    assert answer.mimetype == "text/html"
    policy = answer.headers["Content-Security-Policy"]
    assert policy.startswith("default-src 'none';") and policy.endswith("sandbox allow-scripts")
    assert "allow-same-origin" not in policy
    assert answer.headers["X-Content-Type-Options"] == "nosniff"
    assert answer.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert answer.headers["Cache-Control"] == "private, no-store"


def test_the_owner_downloads_the_trades_as_csv(kept: str) -> None:
    answer = signed_in(app(), ALICE).get(card.url(kept, "trades"))

    assert answer.status_code == 200 and answer.data == CSV
    assert answer.mimetype == "text/csv"
    assert answer.headers["Content-Disposition"].startswith("attachment;")
    assert answer.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"


def test_another_trader_gets_not_found(kept: str) -> None:
    client = signed_in(app(), BOB)

    for name in ("tearsheet", "trades"):
        answer = client.get(card.url(kept, name))
        assert answer.status_code == 404
        assert PAGE not in answer.data and CSV not in answer.data


@pytest.mark.parametrize(
    "path",
    [
        "../alice/{run}/tearsheet",
        "{run}/settings",
        "{run}x/tearsheet",
        "..%2F{run}/tearsheet",
    ],
)
def test_nothing_but_a_run_id_and_one_of_two_names_reaches_a_file(kept: str, path: str) -> None:
    answer = signed_in(app(), ALICE).get(f"{card.ROUTE}/{path.format(run=kept)}")

    assert answer.status_code == 404
    assert PAGE not in answer.data


def test_without_a_sign_in_nothing_is_sent(kept: str) -> None:
    answer = app().test_client().get(card.url(kept, "tearsheet"))

    assert answer.status_code in (302, 401)
    assert PAGE not in answer.data

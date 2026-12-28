"""Tests for Strategy Book mode separation, per-strategy Live/Sandbox routing, and aggregation."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.auth_db as auth_db
import database.strategy_book_db as book
import services.strategy_book_service as book_service
import services.strategy_deployment_service as dep_service
import subscribers.strategy_book_subscriber as book_subscriber

OWNER = "trader-1"
KEY = "trader-1-key"

LEGACY_POSITIONS_TABLE = """
CREATE TABLE strategy_positions (
    id INTEGER PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    strategy VARCHAR(120) NOT NULL,
    symbol VARCHAR(64) NOT NULL,
    exchange VARCHAR(20) NOT NULL,
    product VARCHAR(20) NOT NULL,
    quantity FLOAT NOT NULL DEFAULT 0.0,
    average_price FLOAT NOT NULL DEFAULT 0.0,
    realized_pnl FLOAT NOT NULL DEFAULT 0.0,
    today_realized_pnl FLOAT NOT NULL DEFAULT 0.0,
    trade_date VARCHAR(10),
    updated_at DATETIME NOT NULL,
    UNIQUE (user_id, strategy, symbol, exchange, product)
)
"""


@pytest.fixture
def isolated_book(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'strategy_book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", session)
    monkeypatch.setattr(book, "_initialized", False)
    monkeypatch.setattr(auth_db, "verify_api_key", lambda key: OWNER if key == KEY else None)
    yield engine
    session.remove()
    engine.dispose()


def test_live_and_sandbox_positions_stay_isolated_for_same_strategy(isolated_book):
    book.init_strategy_book_db()

    # Sandbox buy of 10 SBIN @ 500
    book_subscriber.on_order_placed(
        SimpleNamespace(
            mode="analyze",
            strategy="ORB_V1",
            orderid="SB-1",
            symbol="SBIN",
            exchange="NSE",
            product="MIS",
            request_data={},
            api_key=KEY,
        )
    )
    book_subscriber.on_order_update(
        SimpleNamespace(
            orderid="SB-1",
            order_status="complete",
            filled_quantity=10,
            average_price=500.0,
            action="BUY",
        )
    )

    # Live buy of 2 SBIN @ 520 under the same strategy name
    book_subscriber.on_order_placed(
        SimpleNamespace(
            mode="live",
            strategy="ORB_V1",
            orderid="LIVE-1",
            symbol="SBIN",
            exchange="NSE",
            product="MIS",
            request_data={},
            api_key=KEY,
        )
    )
    book_subscriber.on_order_update(
        SimpleNamespace(
            orderid="LIVE-1",
            order_status="complete",
            filled_quantity=2,
            average_price=520.0,
            action="BUY",
        )
    )

    sandbox_legs = book.get_strategy_legs(user_id=OWNER, strategy="ORB_V1", mode="analyze")
    live_legs = book.get_strategy_legs(user_id=OWNER, strategy="ORB_V1", mode="live")

    assert len(sandbox_legs) == 1
    assert sandbox_legs[0]["quantity"] == 10.0
    assert sandbox_legs[0]["average_price"] == 500.0

    assert len(live_legs) == 1
    assert live_legs[0]["quantity"] == 2.0
    assert live_legs[0]["average_price"] == 520.0


def test_legacy_strategy_positions_table_migrates_with_mode_column(isolated_book):
    with isolated_book.begin() as conn:
        conn.exec_driver_sql(LEGACY_POSITIONS_TABLE)
        conn.exec_driver_sql(
            "INSERT INTO strategy_positions "
            "(user_id, strategy, symbol, exchange, product, quantity, average_price, "
            "realized_pnl, today_realized_pnl, trade_date, updated_at) "
            "VALUES ('trader-1', 'LEGACY', 'INFY', 'NSE', 'MIS', 5.0, 1500.0, 0.0, 0.0, "
            "'2026-12-15', '2026-12-15 10:00:00')"
        )

    book.init_strategy_book_db()
    assert book.is_initialized() is True

    # Legacy row stays intact under live, and a sandbox row for the same contract can coexist
    book.record_order_tag("SB-INFY", OWNER, "LEGACY", "INFY", "NSE", "MIS", mode="analyze")
    book.apply_fill("SB-INFY", 3, 1510.0, "BUY")

    live_legs = book.get_strategy_legs(user_id=OWNER, strategy="LEGACY", mode="live")
    sb_legs = book.get_strategy_legs(user_id=OWNER, strategy="LEGACY", mode="analyze")
    assert [(leg["symbol"], leg["quantity"]) for leg in live_legs] == [("INFY", 5.0)]
    assert [(leg["symbol"], leg["quantity"]) for leg in sb_legs] == [("INFY", 3.0)]


def test_per_strategy_deployment_routing_overrides_global_switch(isolated_book, monkeypatch):
    book.init_strategy_book_db()
    book.set_strategy_deployment_mode(OWNER, "STRAT_LIVE", "live")
    book.set_strategy_deployment_mode(OWNER, "STRAT_SANDBOX", "sandbox")

    # Global switch is Sandbox (True)
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: True)
    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_LIVE", api_key=KEY)
    assert (use_analyze, err) == (False, None)

    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_DEFAULT", api_key=KEY)
    assert (use_analyze, err) == (True, None)

    # Global switch is Live (False)
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: False)
    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_SANDBOX", api_key=KEY)
    assert (use_analyze, err) == (True, None)

    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_DEFAULT", api_key=KEY)
    assert (use_analyze, err) == (False, None)

    # Reset back to default removes override
    book.set_strategy_deployment_mode(OWNER, "STRAT_SANDBOX", "default")
    assert book.get_strategy_deployment_mode("STRAT_SANDBOX", user_id=OWNER) is None
    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_SANDBOX", api_key=KEY)
    assert (use_analyze, err) == (False, None)


def test_deployment_routing_fails_closed_on_db_error(isolated_book, monkeypatch):
    book.init_strategy_book_db()

    def _boom(_strategy, user_id=None):
        raise book.StrategyBookUnavailable("disk read failed")

    monkeypatch.setattr(dep_service, "get_strategy_deployment_mode", _boom)
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: False)

    use_analyze, err = dep_service.resolve_strategy_analyze_mode("STRAT_A", api_key=KEY)
    assert use_analyze is True
    assert err is not None
    assert "STRAT_A" in err


def test_cancel_or_modify_routes_to_orders_original_mode(isolated_book, monkeypatch):
    book.init_strategy_book_db()
    book.record_order_tag("ORD-LIVE-9", OWNER, "STRAT_1", "RELIANCE", "NSE", "MIS", mode="live")
    book.record_order_tag("ORD-SB-9", OWNER, "STRAT_1", "RELIANCE", "NSE", "MIS", mode="analyze")

    # Even if global mode is Sandbox, cancelling ORD-LIVE-9 must go to Live
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: True)
    use_analyze, err = dep_service.resolve_order_analyze_mode("ORD-LIVE-9", api_key=KEY)
    assert (use_analyze, err) == (False, None)

    # Even if global mode is Live, cancelling ORD-SB-9 must go to Sandbox
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: False)
    use_analyze, err = dep_service.resolve_order_analyze_mode("ORD-SB-9", api_key=KEY)
    assert (use_analyze, err) == (True, None)


def test_strategy_book_snapshot_aggregates_live_and_sandbox(isolated_book, monkeypatch):
    book.init_strategy_book_db()
    book.set_strategy_deployment_mode(OWNER, "STRAT_LIVE", "live")
    book.set_strategy_deployment_mode(OWNER, "STRAT_PRECONFIG", "sandbox")

    book.record_order_tag("L-1", OWNER, "STRAT_LIVE", "SBIN", "NSE", "MIS", mode="live")
    book.apply_fill("L-1", 10, 500.0, "BUY")

    book.record_order_tag("S-1", OWNER, "STRAT_SB", "TCS", "NSE", "MIS", mode="analyze")
    book.apply_fill("S-1", 5, 4000.0, "BUY")

    monkeypatch.setattr(book_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(
        book_service,
        "_fetch_live_books",
        lambda _tok, _brk: (
            [
                {
                    "orderid": "L-1",
                    "symbol": "SBIN",
                    "exchange": "NSE",
                    "action": "BUY",
                    "quantity": 10,
                    "price": 500.0,
                    "pricetype": "MARKET",
                    "product": "MIS",
                    "order_status": "complete",
                    "timestamp": "10:00:00",
                }
            ],
            [
                {
                    "orderid": "L-1",
                    "symbol": "SBIN",
                    "exchange": "NSE",
                    "action": "BUY",
                    "quantity": 10,
                    "average_price": 500.0,
                    "trade_value": 5000.0,
                    "product": "MIS",
                    "timestamp": "10:00:01",
                }
            ],
            [
                {
                    "symbol": "SBIN",
                    "exchange": "NSE",
                    "product": "MIS",
                    "quantity": 10,
                    "average_price": 500.0,
                    "ltp": 515.0,
                    "pnl": 150.0,
                }
            ],
            [],
        ),
    )
    monkeypatch.setattr(
        book_service,
        "_fetch_sandbox_books",
        lambda _key: (
            [
                {
                    "orderid": "S-1",
                    "strategy": "STRAT_SB",
                    "symbol": "TCS",
                    "exchange": "NSE",
                    "action": "BUY",
                    "quantity": 5,
                    "price": 4000.0,
                    "pricetype": "MARKET",
                    "product": "MIS",
                    "order_status": "complete",
                    "timestamp": "10:05:00",
                }
            ],
            [
                {
                    "orderid": "S-1",
                    "strategy": "STRAT_SB",
                    "symbol": "TCS",
                    "exchange": "NSE",
                    "action": "BUY",
                    "quantity": 5,
                    "average_price": 4000.0,
                    "trade_value": 20000.0,
                    "product": "MIS",
                    "timestamp": "10:05:01",
                }
            ],
            [
                {
                    "symbol": "TCS",
                    "exchange": "NSE",
                    "product": "MIS",
                    "quantity": 5,
                    "average_price": 4000.0,
                    "ltp": 3980.0,
                    "pnl": -100.0,
                }
            ],
            [],
        ),
    )

    snap = book_service.get_strategy_book_snapshot(
        user_id=OWNER,
        auth_token="tok",
        broker="zerodha",
        api_key=KEY,
        view_mode="all",
    )

    assert snap["status"] == "success"
    assert snap["global_mode"] == "sandbox"
    by_name = {s["strategy"]: s for s in snap["strategies"]}
    assert set(by_name.keys()) == {"STRAT_LIVE", "STRAT_PRECONFIG", "STRAT_SB"}
    assert by_name["STRAT_LIVE"]["deployment_mode"] == "live"
    assert by_name["STRAT_LIVE"]["effective_mode"] == "live"
    assert by_name["STRAT_LIVE"]["unrealized_pnl"] == 150.0
    assert by_name["STRAT_SB"]["unrealized_pnl"] == -100.0
    assert snap["summary"]["total_pnl"] == 50.0
    assert snap["summary"]["total_orders"] == 2
    assert snap["summary"]["total_trades"] == 2


def test_remove_strategy_deletes_flat_rule_and_blocks_active_positions(isolated_book, monkeypatch):
    book.init_strategy_book_db()
    book.set_strategy_deployment_mode(OWNER, "EMPTY_RULE", "sandbox")
    book.set_strategy_deployment_mode(OWNER, "ACTIVE_STRAT", "live")
    book.record_order_tag("ACT-1", OWNER, "ACTIVE_STRAT", "SBIN", "NSE", "MIS", mode="live")
    book.apply_fill("ACT-1", 5, 500.0, "BUY")

    monkeypatch.setattr(book_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(book_service, "_fetch_live_books", lambda _t, _b: ([], [], [], []))
    monkeypatch.setattr(book_service, "_fetch_sandbox_books", lambda _k: ([], [], [], []))

    # Removing an active strategy with open positions is refused
    ok, resp, code = book_service.remove_strategy(
        user_id=OWNER,
        auth_token="tok",
        broker="zerodha",
        api_key=KEY,
        strategy="ACTIVE_STRAT",
    )
    assert ok is False
    assert code == 409
    assert "open positions" in resp["message"].lower()

    # Removing a flat / configured-only strategy succeeds and disappears from the snapshot
    ok, resp, code = book_service.remove_strategy(
        user_id=OWNER,
        auth_token="tok",
        broker="zerodha",
        api_key=KEY,
        strategy="EMPTY_RULE",
    )
    assert ok is True
    assert code == 200
    assert book.get_strategy_deployment_mode("EMPTY_RULE", user_id=OWNER) is None


def test_detect_script_order_tag_and_alias_routing(isolated_book, tmp_path, monkeypatch):
    book.init_strategy_book_db()

    s1 = tmp_path / "copier.py"
    s1.write_text('STRATEGY_NAME = "telegram_copier"\n', encoding="utf-8")
    assert book_service.detect_script_order_tag(str(s1), "Telegram copier") == "telegram_copier"

    s2 = tmp_path / "combined.py"
    s2.write_text(
        'STRATEGY_NAME = os.environ.get("COMBINED_V1_STRATEGY_NAME", "NIFTY_COMBINED_V1")\n',
        encoding="utf-8",
    )
    assert book_service.detect_script_order_tag(str(s2), "Nifty combined") == "NIFTY_COMBINED_V1"

    s3 = tmp_path / "env_name.py"
    s3.write_text('STRATEGY_NAME = os.getenv("STRATEGY_NAME", "fallback")\n', encoding="utf-8")
    assert book_service.detect_script_order_tag(str(s3), "My Display Name") == "My Display Name"

    s4 = tmp_path / "insider.py"
    s4.write_text(
        'client.placeorder(strategy="TradeFinderInsider", symbol="SBIN")\n', encoding="utf-8"
    )
    assert book_service.detect_script_order_tag(str(s4), "Tradefinder") == "TradeFinderInsider"

    # Setting Live on display name with order_tag routes orders carrying order_tag to Live
    book.set_strategy_deployment_mode(
        OWNER,
        "Telegram copier",
        "live",
        capital=200000.0,
        multiplier=2,
        order_tag="telegram_copier",
        update_metadata=True,
    )
    monkeypatch.setattr(dep_service, "get_analyze_mode", lambda: True)
    use_analyze, err = dep_service.resolve_strategy_analyze_mode("telegram_copier", api_key=KEY)
    assert (use_analyze, err) == (False, None)


def test_load_hosted_python_strategies_uses_real_python_strategy_exports(tmp_path, monkeypatch):
    import blueprints.python_strategy as py_strat

    script = tmp_path / "sample.py"
    script.write_text('STRATEGY_NAME = "demo_tag"\n', encoding="utf-8")

    fake_configs = {
        "demo_20261216": {
            "name": "Demo Hosted Strategy",
            "file_path": str(script),
            "file_name": "sample.py",
            "exchange": "NFO",
            "is_running": False,
            "is_scheduled": True,
            "user_id": OWNER,
            "schedule_start": "09:15",
            "schedule_stop": "15:30",
            "schedule_days": ["mon", "tue"],
            "created_at": "2026-12-16T09:00:00+05:30",
        }
    }
    monkeypatch.setattr(py_strat, "STRATEGY_CONFIGS", fake_configs)
    monkeypatch.setattr(py_strat, "RUNNING_STRATEGIES", {"demo_20261216": object()})

    hosted = book_service._load_hosted_python_strategies(OWNER)
    assert len(hosted) == 1
    assert hosted[0]["python_id"] == "demo_20261216"
    assert hosted[0]["display_name"] == "Demo Hosted Strategy"
    assert hosted[0]["detected_order_tag"] == "demo_tag"
    assert hosted[0]["runtime_status"] == "running"

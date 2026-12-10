"""A routine's run key at /api/v1: what it may read, and its orders through every order guard.

The broker is never reached: each test fakes the service, the broker, the
Action Center queue or the Sandbox at its edge, and the quote and funds reads
the agent's order guard makes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy.orm import scoped_session, sessionmaker

import database.auth_db as auth_db
from database.engine_factory import create_db_engine
from database.order_mode import OrderMode
from services.agent import routine_keys, routine_orders, routine_trading
from services.agent.safety import risk
from services.agent.safety.risk import RiskCode
from services.agent.settings import default_risk_limits

ACCOUNT_KEY = "a" * 24 + "-the-accounts-own-api-key-" + "b" * 14
ROUTINE = 7
TAG = routine_keys.strategy_of(ROUTINE)
ORDER = {
    "strategy": "anything the script says",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "MARKET",
    "product": "MIS",
}


@pytest.fixture(autouse=True)
def account(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[None]:
    """The account ``trader`` with an API key, in a scratch auth database."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(auth_db, "db_session", session)
    original_query = auth_db.Base.__dict__["query"]
    auth_db.Base.query = session.query_property()
    auth_db.Base.metadata.create_all(engine)
    caches = (
        auth_db.auth_cache,
        auth_db.feed_token_cache,
        auth_db.broker_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
        auth_db.order_mode_cache,
    )
    for cache in caches:
        cache.clear()
    auth_db.upsert_api_key("trader", ACCOUNT_KEY)
    yield
    for cache in caches:
        cache.clear()
    session.remove()
    auth_db.Base.query = original_query
    engine.dispose()


Limits = Callable[..., None]


@pytest.fixture(autouse=True)
def agent_limits(monkeypatch: pytest.MonkeyPatch) -> Iterator[Limits]:
    """The agent's order limits with trading on, read fresh by the guard on every call."""
    held = [replace(default_risk_limits(), trading_enabled=True, duplicate_order_window_seconds=0)]

    def change(**changes: Any) -> None:
        held[0] = replace(held[0], **changes)

    monkeypatch.setattr(risk, "get_risk_limits", lambda: held[0])
    risk.clear_guards()
    yield change
    risk.clear_guards()


@pytest.fixture(autouse=True)
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The guard's quote and funds reads, faked: SBIN at 800 and ten lakh free; the keys they used."""
    used: list[str] = []

    def account_reads(api_key: str | None) -> routine_orders.Reads:
        used.append(str(api_key))
        return routine_orders.Reads(
            price=lambda _symbol, _exchange: Decimal("800"), funds=lambda: Decimal("1000000")
        )

    monkeypatch.setattr(routine_orders, "account_reads", account_reads)
    return used


@pytest.fixture
def client() -> Iterator[FlaskClient]:
    from limiter import limiter
    from restx_api import api_v1_bp

    enabled = limiter.enabled
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["SECRET_KEY"] = "test"
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(api_v1_bp)
    routine_keys.install(api_v1_bp, app)
    yield app.test_client()
    limiter.enabled = enabled


@pytest.fixture
def sandbox_off(monkeypatch: pytest.MonkeyPatch) -> None:
    import database.settings_db as settings_db

    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: False)


def key(refusal: str = "", seconds: float = 30) -> str:
    return routine_keys.issue("trader", ROUTINE, seconds=seconds, refusal=refusal)


@pytest.fixture
def placed(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The place order service, faked: what reached it."""
    import restx_api.place_order as place_order_endpoint

    calls: list[dict[str, Any]] = []

    def fake_place_order(order_data: dict[str, Any], api_key: str) -> Any:
        calls.append({"order": dict(order_data), "api_key": api_key})
        return True, {"status": "success", "orderid": f"O{len(calls)}"}, 200

    monkeypatch.setattr(place_order_endpoint, "place_order", fake_place_order)
    return calls


def test_a_read_reaches_its_service_with_the_accounts_key(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import restx_api.funds as funds_endpoint

    seen: list[str] = []

    def fake_funds(api_key: str) -> Any:
        seen.append(api_key)
        return True, {"status": "success", "data": {}}, 200

    monkeypatch.setattr(funds_endpoint, "get_funds", fake_funds)
    run_key = key(routine_keys_refusal())

    answer = client.post("/api/v1/funds", json={"apikey": run_key})

    assert answer.status_code == 200, answer.get_json()
    assert seen == [ACCOUNT_KEY]
    assert ACCOUNT_KEY not in answer.get_data(as_text=True)


def routine_keys_refusal() -> str:
    from services.agent import routine_kinds

    return routine_kinds.NOT_ALLOWED


@pytest.mark.usefixtures("sandbox_off")
def test_an_order_is_refused_without_places_orders(
    client: FlaskClient, placed: list[dict[str, Any]]
) -> None:
    run_key = key(routine_keys_refusal())

    answer = client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER})

    assert answer.status_code == 403
    assert answer.get_json()["message"] == routine_keys_refusal()
    assert placed == []
    [order] = routine_keys.end(run_key)
    assert order["result"] == "refused"
    assert order["symbol"] == "SBIN"


@pytest.mark.usefixtures("sandbox_off")
def test_an_allowed_order_carries_the_routines_name_and_the_accounts_key(
    client: FlaskClient, placed: list[dict[str, Any]]
) -> None:
    run_key = key()

    answer = client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER})

    assert answer.status_code == 200, answer.get_json()
    [call] = placed
    assert call["api_key"] == ACCOUNT_KEY
    assert call["order"]["strategy"] == TAG
    [order] = routine_keys.end(run_key)
    assert (order["result"], order["orderid"], order["sandbox"]) == ("done", "O1", False)


@pytest.mark.usefixtures("sandbox_off")
def test_a_run_makes_at_most_its_share_of_order_calls(
    client: FlaskClient, placed: list[dict[str, Any]]
) -> None:
    run_key = key()
    answers = [
        client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER}).status_code
        for _ in range(routine_trading.CALLS_PER_RUN + 1)
    ]

    assert answers == [200] * routine_trading.CALLS_PER_RUN + [403]
    assert len(placed) == routine_trading.CALLS_PER_RUN
    assert routine_keys.end(run_key)[-1]["message"] == routine_keys.TOO_MANY


@pytest.mark.usefixtures("sandbox_off")
def test_in_semi_auto_the_order_waits_in_the_action_center(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import services.order_router_service as router

    queued: list[dict[str, Any]] = []

    def queue_order(api_key: str, order_data: dict[str, Any], api_type: str) -> Any:
        queued.append({"api_key": api_key, "order": dict(order_data), "type": api_type})
        return (
            True,
            {
                "status": "success",
                "message": "Order queued for approval in Action Center",
                "mode": "semi_auto",
                "pending_order_id": 42,
            },
            200,
        )

    monkeypatch.setattr(router, "order_mode_for_api_key", lambda _key: OrderMode.SEMI_AUTO)
    monkeypatch.setattr(router, "queue_order", queue_order)
    run_key = key()

    answer = client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER})

    assert answer.status_code == 200, answer.get_json()
    [held] = queued
    assert held["api_key"] == ACCOUNT_KEY
    assert held["order"]["strategy"] == TAG
    [order] = routine_keys.end(run_key)
    assert (order["result"], order["pending_order_id"]) == ("queued for approval", "42")


def test_in_the_analyzer_the_order_stays_in_the_sandbox(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, agent_limits: Limits
) -> None:
    import database.settings_db as settings_db
    import services.order_router_service as router
    import services.place_order_service as service
    import services.sandbox_service as sandbox

    sandboxed: list[dict[str, Any]] = []

    def sandbox_place_order(order_data: dict[str, Any], api_key: str, *args: Any, **kw: Any) -> Any:
        sandboxed.append(dict(order_data))
        return True, {"status": "success", "orderid": "S1", "mode": "analyze"}, 200

    def no_broker(_name: str) -> None:
        raise AssertionError("an order in the analyzer reached a broker")

    agent_limits(require_analyzer_mode=True)
    monkeypatch.setattr(router, "order_mode_for_api_key", lambda _key: OrderMode.AUTO)
    monkeypatch.setattr(service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(service, "get_auth_token_broker", lambda _key: ("token", "fake"))
    monkeypatch.setattr(service, "import_broker_module", no_broker)
    monkeypatch.setattr(service.bus, "publish", lambda _event: None)
    monkeypatch.setattr(sandbox, "sandbox_place_order", sandbox_place_order)
    run_key = key()

    answer = client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER})

    assert answer.status_code == 200, answer.get_json()
    [order_data] = sandboxed
    assert order_data["strategy"] == TAG
    [order] = routine_keys.end(run_key)
    assert (order["result"], order["sandbox"]) == ("done", True)


def place(client: FlaskClient, run_key: str, **order: Any) -> Any:
    return client.post("/api/v1/placeorder", json={"apikey": run_key, **ORDER, **order})


@pytest.mark.usefixtures("sandbox_off")
@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"trading_enabled": False}, RiskCode.TRADING_DISABLED),
        ({"kill_switch_engaged": True}, RiskCode.KILL_SWITCH),
        ({"require_analyzer_mode": True}, RiskCode.ANALYZER_REQUIRED),
        ({"symbol_blocklist": frozenset({"SBIN"})}, RiskCode.SYMBOL_BLOCKED),
        ({"allowed_exchanges": frozenset({"BSE"})}, RiskCode.EXCHANGE_NOT_ALLOWED),
        ({"allowed_products": frozenset({"CNC"})}, RiskCode.PRODUCT_NOT_ALLOWED),
        ({"max_order_quantity": 1}, RiskCode.QUANTITY_EXCEEDED),
        ({"max_order_value": Decimal("1000")}, RiskCode.NOTIONAL_EXCEEDED),
    ],
)
def test_the_agents_order_guard_refuses_what_it_refuses_in_a_chat(
    client: FlaskClient,
    placed: list[dict[str, Any]],
    agent_limits: Limits,
    changes: dict[str, Any],
    code: str,
) -> None:
    agent_limits(**changes)
    run_key = key()

    answer = place(client, run_key, quantity="2")

    assert answer.status_code == 403
    assert f"[{code}]" in answer.get_json()["message"]
    assert placed == []
    [order] = routine_keys.end(run_key)
    assert order["result"] == "refused"
    assert f"[{code}]" in order["message"]


@pytest.mark.usefixtures("sandbox_off")
def test_the_guard_reads_with_the_accounts_key(
    client: FlaskClient, placed: list[dict[str, Any]], reads: list[str]
) -> None:
    assert place(client, key()).status_code == 200
    assert reads == [ACCOUNT_KEY]


@pytest.mark.usefixtures("sandbox_off")
def test_turning_agent_trading_off_refuses_the_runs_next_order(
    client: FlaskClient, placed: list[dict[str, Any]], agent_limits: Limits
) -> None:
    run_key = key()
    assert place(client, run_key).status_code == 200

    agent_limits(trading_enabled=False)

    assert place(client, run_key, quantity="2").status_code == 403
    assert len(placed) == 1


@pytest.mark.usefixtures("sandbox_off")
def test_a_repeat_inside_the_duplicate_window_is_refused_in_any_run(
    client: FlaskClient, placed: list[dict[str, Any]], agent_limits: Limits
) -> None:
    agent_limits(duplicate_order_window_seconds=60)
    first, second = key(), key()

    assert place(client, first).status_code == 200
    again = place(client, second)

    assert again.status_code == 403
    assert f"[{RiskCode.DUPLICATE_ORDER}]" in again.get_json()["message"]
    assert len(placed) == 1


@pytest.mark.usefixtures("sandbox_off")
def test_the_session_cap_counts_one_runs_orders(
    client: FlaskClient, placed: list[dict[str, Any]], agent_limits: Limits
) -> None:
    agent_limits(max_orders_per_session=1)
    run_key = key()

    assert place(client, run_key).status_code == 200
    capped = place(client, run_key, quantity="2")
    routine_keys.end(run_key)

    assert f"[{RiskCode.SESSION_CAP_REACHED}]" in capped.get_json()["message"]
    assert place(client, key(), quantity="3").status_code == 200
    assert len(placed) == 2


@pytest.mark.usefixtures("sandbox_off")
def test_an_order_the_endpoint_did_not_take_gives_back_its_place(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, agent_limits: Limits
) -> None:
    import restx_api.place_order as place_order_endpoint

    answers = iter(
        [
            (False, {"status": "error", "message": "The broker said no"}, 400),
            (True, {"status": "success", "orderid": "O2"}, 200),
        ]
    )
    monkeypatch.setattr(place_order_endpoint, "place_order", lambda **_kw: next(answers))
    agent_limits(max_orders_per_session=1)
    run_key = key()

    assert place(client, run_key).status_code == 400
    assert place(client, run_key).status_code == 200
    failed, done = routine_keys.end(run_key)
    assert (failed["result"], failed["message"]) == ("failed", "The broker said no")
    assert done["result"] == "done"


@pytest.mark.usefixtures("sandbox_off")
@pytest.mark.parametrize("path", ["/api/v1/cancelallorder", "/api/v1/closeposition"])
def test_sweeping_the_account_needs_the_agents_bulk_switch(client: FlaskClient, path: str) -> None:
    run_key = key()

    answer = client.post(path, json={"apikey": run_key, "strategy": "x"})

    assert answer.status_code == 403
    assert f"[{RiskCode.BULK_NOT_ALLOWED}]" in answer.get_json()["message"]


@pytest.mark.usefixtures("sandbox_off")
@pytest.mark.parametrize(
    ("path", "body", "code"),
    [
        (
            "/api/v1/basketorder",
            {"orders": [dict(ORDER), {**ORDER, "symbol": "BLOCKED"}]},
            RiskCode.SYMBOL_BLOCKED,
        ),
        ("/api/v1/basketorder", {"orders": []}, RiskCode.EMPTY_BASKET),
        ("/api/v1/placesmartorder", {**ORDER, "position_size": "5"}, RiskCode.UNKNOWN_OPERATION),
        ("/api/v1/optionsorder", dict(ORDER), RiskCode.UNKNOWN_OPERATION),
    ],
)
def test_a_call_the_guard_cannot_pass_never_reaches_its_endpoint(
    client: FlaskClient,
    agent_limits: Limits,
    path: str,
    body: dict[str, Any],
    code: str,
) -> None:
    agent_limits(symbol_blocklist=frozenset({"BLOCKED"}))
    run_key = key()

    answer = client.post(path, json={"apikey": run_key, **body})

    assert answer.status_code == 403
    assert f"[{code}]" in answer.get_json()["message"]


@pytest.mark.usefixtures("sandbox_off")
def test_a_runs_guard_ends_with_its_run(client: FlaskClient, placed: list[dict[str, Any]]) -> None:
    run_key = key()
    assert place(client, run_key).status_code == 200

    routine_keys.end(run_key)

    assert not [name for name in risk._guards if name.startswith("routine-run-")]


def test_an_ended_or_expired_key_is_refused(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = key()
    routine_keys.end(ended)
    expired = key(seconds=-routine_keys.GRACE_SECONDS - 1)

    for run_key in (ended, expired):
        answer = client.post("/api/v1/funds", json={"apikey": run_key})
        assert answer.status_code == 403
        assert answer.get_json()["message"] == routine_keys.ENDED


@pytest.mark.parametrize(
    ("path", "says"),
    [
        ("/api/v1/analyzer/toggle", routine_keys.NOT_FOR_ROUTINES),
        ("/api/v1/telegram/notify", routine_keys.NOT_FOR_ROUTINES),
        ("/api/v1/strategy/start", routine_keys.NO_STRATEGIES),
    ],
)
def test_what_a_routine_may_not_reach_is_refused(client: FlaskClient, path: str, says: str) -> None:
    answer = client.post(path, json={"apikey": key(), "mode": True})
    assert answer.status_code == 403
    assert answer.get_json()["message"] == says


def test_a_key_in_a_header_is_refused(client: FlaskClient) -> None:
    answer = client.post("/api/v1/funds", json={}, headers={"X-API-KEY": key()})
    assert answer.status_code == 403
    assert answer.get_json()["message"] == routine_keys.IN_HEADER


def test_an_api_key_takes_todays_path(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import restx_api.funds as funds_endpoint

    seen: list[str] = []

    def fake_funds(api_key: str) -> Any:
        seen.append(api_key)
        return True, {"status": "success", "data": {}}, 200

    monkeypatch.setattr(funds_endpoint, "get_funds", fake_funds)

    answer = client.post("/api/v1/funds", json={"apikey": ACCOUNT_KEY})

    assert answer.status_code == 200
    assert seen == [ACCOUNT_KEY]


def test_a_routines_strategy_name_is_known_as_one() -> None:
    assert routine_keys.is_routine_strategy(TAG)
    assert not routine_keys.is_routine_strategy("OpenAlgo Routines are great")
    assert not routine_keys.is_routine_strategy(None)


def test_the_gate_is_installed_once(client: FlaskClient) -> None:
    from restx_api import api_v1_bp

    app = client.application
    routine_keys.install(api_v1_bp, app)
    hooks = app.before_request_funcs[api_v1_bp.name]
    assert hooks.count(routine_keys._gate) == 1


@pytest.mark.usefixtures("sandbox_off")
def test_each_leg_of_a_basket_counts_as_an_order_call(
    client: FlaskClient, placed: list[dict[str, Any]]
) -> None:
    run_key = key()
    legs = [dict(ORDER)] * (routine_trading.CALLS_PER_RUN + 1)

    too_many = client.post("/api/v1/basketorder", json={"apikey": run_key, "orders": legs})
    singles = [place(client, run_key).status_code for _ in range(routine_trading.CALLS_PER_RUN - 1)]
    two_legs = client.post("/api/v1/basketorder", json={"apikey": run_key, "orders": legs[:2]})

    assert too_many.status_code == 403
    assert too_many.get_json()["message"] == routine_keys.TOO_MANY
    assert singles == [200] * (routine_trading.CALLS_PER_RUN - 1)
    assert two_legs.status_code == 403
    assert two_legs.get_json()["message"] == routine_keys.TOO_MANY


@pytest.mark.usefixtures("sandbox_off")
def test_places_orders_is_asked_again_at_each_order_call(
    client: FlaskClient, placed: list[dict[str, Any]]
) -> None:
    now: list[str] = [""]
    run_key = routine_keys.issue("trader", ROUTINE, seconds=30, refusal="", recheck=lambda: now[0])
    assert place(client, run_key).status_code == 200

    now[0] = "Places orders was turned off."
    answer = place(client, run_key, quantity="2")

    assert answer.status_code == 403
    assert answer.get_json()["message"] == "Places orders was turned off."
    assert len(placed) == 1


@pytest.mark.usefixtures("sandbox_off")
@pytest.mark.parametrize(
    ("price", "funds", "path", "body", "code"),
    [
        (None, Decimal("1000000"), "/api/v1/placeorder", dict(ORDER), routine_orders.QUOTE_UNREAD),
        (Decimal("800"), None, "/api/v1/placeorder", dict(ORDER), routine_orders.FUNDS_UNREAD),
        (
            Decimal("800"),
            None,
            "/api/v1/basketorder",
            {"orders": [{**ORDER, "action": "SELL"}, dict(ORDER)]},
            routine_orders.FUNDS_UNREAD,
        ),
        (
            None,
            Decimal("1000000"),
            "/api/v1/basketorder",
            {"orders": [dict(ORDER)]},
            routine_orders.QUOTE_UNREAD,
        ),
        (
            None,
            Decimal("1000000"),
            "/api/v1/modifyorder",
            {**ORDER, "orderid": "O1", "price": "0"},
            routine_orders.QUOTE_UNREAD,
        ),
    ],
)
def test_an_order_whose_quote_or_funds_cannot_be_read_is_refused(
    client: FlaskClient,
    placed: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    price: Decimal | None,
    funds: Decimal | None,
    path: str,
    body: dict[str, Any],
    code: str,
) -> None:
    monkeypatch.setattr(
        routine_orders,
        "account_reads",
        lambda _api_key: routine_orders.Reads(
            price=lambda _symbol, _exchange: price, funds=lambda: funds
        ),
    )
    run_key = key()

    answer = client.post(path, json={"apikey": run_key, **body})

    assert answer.status_code == 403
    assert f"[{code}]" in answer.get_json()["message"]
    assert placed == []
    held = routine_keys.holder(run_key)
    assert held is not None
    assert routine_orders.guard_of(held.run).orders_claimed == 0


@pytest.mark.usefixtures("sandbox_off")
def test_a_sell_is_sent_when_the_funds_cannot_be_read(
    client: FlaskClient, placed: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[str] = []

    def funds() -> Decimal | None:
        read.append("funds")
        return None

    reads = routine_orders.Reads(price=lambda _symbol, _exchange: Decimal("800"), funds=funds)
    monkeypatch.setattr(routine_orders, "account_reads", lambda _api_key: reads)
    run_key = key()

    sell = place(client, run_key, action="SELL")
    exit_basket = routine_orders.checked(
        "basketorder",
        {"orders": [{**ORDER, "action": "SELL", "quantity": "2"}]},
        routine_orders.guard_of("an-exit-run"),
        reads,
    )

    assert sell.status_code == 200, sell.get_json()
    assert exit_basket.allowed, exit_basket
    assert read == []


@pytest.mark.usefixtures("sandbox_off")
def test_the_funds_are_read_once_a_run(
    client: FlaskClient, placed: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = [None, Decimal("1000000"), Decimal("0")]

    def funds() -> Decimal | None:
        return answers.pop(0)

    monkeypatch.setattr(
        routine_orders,
        "account_reads",
        lambda _api_key: routine_orders.Reads(
            price=lambda _symbol, _exchange: Decimal("800"), funds=funds
        ),
    )
    run_key = key()

    unread = place(client, run_key)
    first = place(client, run_key, quantity="2")
    second = place(client, run_key, quantity="3")

    assert unread.status_code == 403
    assert f"[{routine_orders.FUNDS_UNREAD}]" in unread.get_json()["message"]
    assert (first.status_code, second.status_code) == (200, 200)
    assert answers == [Decimal("0")]
    routine_keys.end(run_key)
    another = key()
    assert place(client, another, quantity="4").status_code == 403
    assert answers == []

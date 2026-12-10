"""A routine's run key at /api/v1: what it may read, and its orders through every order guard.

The broker is never reached: each test fakes the service, the broker, the
Action Center queue or the Sandbox at its edge.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy.orm import scoped_session, sessionmaker

import database.auth_db as auth_db
from database.engine_factory import create_db_engine
from database.order_mode import OrderMode
from services.agent import routine_keys, routine_trading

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
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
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

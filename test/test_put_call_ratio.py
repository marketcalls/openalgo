"""The put-call ratio where there are no calls to divide by.

PCR is the put open interest over the call open interest, and the same for
volume. With no call open interest the division has no answer. A 0 in its place
is a reading of its own, a book that holds calls and not one put, so a chain
whose calls carry no open interest must answer with no ratio at all.

The figures are worked by hand. Calls 12,00,000 + 30,00,000 + 45,00,000 =
87,00,000 and puts 24,00,000 + 15,00,000 + 7,50,000 = 46,50,000, so the OI
ratio is 0.5345, served as 0.53. Call volume 1,000 + 2,000 + 3,000 = 6,000 and
put volume 3,300 + 2,200 + 1,100 = 6,600, so the volume ratio is 1.1.
"""

from __future__ import annotations

from typing import Any

import pytest
from flask import Flask

import utils.session as session_utils
from blueprints import gex as gex_blueprint
from blueprints import oitracker as oitracker_blueprint
from services import gex_service, oi_tracker_service

STRIKES = (25700.0, 25750.0, 25800.0)
SPOT = 25752.8
CALL_OI = (1_200_000, 3_000_000, 4_500_000)
PUT_OI = (2_400_000, 1_500_000, 750_000)
CALL_VOLUME = (1_000, 2_000, 3_000)
PUT_VOLUME = (3_300, 2_200, 1_100)
NONE = (0, 0, 0)
REQUEST = {"underlying": "NIFTY", "exchange": "NFO", "expiry_date": "29DEC26"}


def _leg(strike: float, side: str, oi: int, volume: int) -> dict[str, Any]:
    intrinsic = max(SPOT - strike, 0.0) if side == "CE" else max(strike - SPOT, 0.0)
    return {
        "symbol": f"NIFTY29DEC26{int(strike)}{side}",
        "ltp": round(intrinsic + 120.0, 2),
        "oi": oi,
        "volume": volume,
        "lotsize": 75,
    }


def _serve_chain(
    monkeypatch: pytest.MonkeyPatch,
    call_oi: tuple[int, ...] = CALL_OI,
    put_oi: tuple[int, ...] = PUT_OI,
    call_volume: tuple[int, ...] = CALL_VOLUME,
    put_volume: tuple[int, ...] = PUT_VOLUME,
) -> None:
    chain = {
        "status": "success",
        "underlying": "NIFTY",
        "underlying_ltp": SPOT,
        "atm_strike": 25750.0,
        "chain": [
            {
                "strike": strike,
                "ce": _leg(strike, "CE", call_oi[at], call_volume[at]),
                "pe": _leg(strike, "PE", put_oi[at], put_volume[at]),
            }
            for at, strike in enumerate(STRIKES)
        ],
    }
    for service in (oi_tracker_service, gex_service):
        monkeypatch.setattr(service, "get_option_chain", lambda **_request: (True, chain, 200))
        monkeypatch.setattr(service, "_get_nearest_futures_price", lambda **_request: None)
    monkeypatch.setattr(
        gex_service,
        "calculate_greeks",
        lambda **_option: (True, {"status": "success", "greeks": {"gamma": 0.0012}}, 200),
    )


def _oi_data() -> dict[str, Any]:
    ok, response, _status = oi_tracker_service.get_oi_data(api_key="key", **REQUEST)
    assert ok, response
    return response


def _max_pain() -> dict[str, Any]:
    ok, response, _status = oi_tracker_service.calculate_max_pain(api_key="key", **REQUEST)
    assert ok, response
    return response


def _gex() -> dict[str, Any]:
    ok, response, _status = gex_service.get_gex_data(api_key="key", **REQUEST)
    assert ok, response
    return response


class TestAChainWithBothSides:
    def test_the_ratio_is_puts_over_calls(self, monkeypatch):
        _serve_chain(monkeypatch)

        response = _oi_data()

        assert (response["total_pe_oi"], response["total_ce_oi"]) == (4_650_000, 8_700_000)
        assert (response["pcr_oi"], response["pcr_volume"]) == (0.53, 1.1)
        assert _gex()["pcr_oi"] == 0.53
        assert (_max_pain()["pcr_oi"], _max_pain()["pcr_volume"]) == (0.53, 1.1)

    def test_calls_and_no_puts_is_a_ratio_of_zero(self, monkeypatch):
        _serve_chain(monkeypatch, put_oi=NONE, put_volume=NONE)

        response = _oi_data()

        assert (response["pcr_oi"], response["pcr_volume"]) == (0, 0)
        assert response["pcr_oi"] is not None and response["pcr_volume"] is not None
        gex_ratio = _gex()["pcr_oi"]
        assert gex_ratio == 0 and gex_ratio is not None


class TestNoCallOpenInterest:
    def test_the_oi_tracker_answers_no_ratio(self, monkeypatch):
        _serve_chain(monkeypatch, call_oi=NONE)

        response = _oi_data()

        assert (response["total_ce_oi"], response["total_pe_oi"]) == (0, 4_650_000)
        assert response["pcr_oi"] is None
        assert response["pcr_volume"] == 1.1

    def test_the_gex_dashboard_answers_no_ratio(self, monkeypatch):
        _serve_chain(monkeypatch, call_oi=NONE)

        assert _gex()["pcr_oi"] is None

    def test_max_pain_passes_no_ratio_on(self, monkeypatch):
        _serve_chain(monkeypatch, call_oi=NONE)

        response = _max_pain()

        assert response["pcr_oi"] is None
        assert response["pcr_volume"] == 1.1

    def test_a_chain_with_no_open_interest_at_all_has_no_ratio(self, monkeypatch):
        _serve_chain(monkeypatch, call_oi=NONE, put_oi=NONE)

        assert _oi_data()["pcr_oi"] is None
        assert _gex()["pcr_oi"] is None


class TestNoCallVolume:
    def test_the_volume_ratio_is_none_and_the_oi_ratio_stands(self, monkeypatch):
        _serve_chain(monkeypatch, call_volume=NONE)

        response = _oi_data()

        assert response["pcr_volume"] is None
        assert response["pcr_oi"] == 0.53

    def test_max_pain_passes_it_on(self, monkeypatch):
        _serve_chain(monkeypatch, call_volume=NONE)

        response = _max_pain()

        assert response["pcr_volume"] is None
        assert response["pcr_oi"] == 0.53


class TestWhatThePagesAreSent:
    @pytest.fixture
    def page(self, monkeypatch):
        monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)
        for blueprint in (oitracker_blueprint, gex_blueprint):
            monkeypatch.setattr(blueprint, "get_api_key_for_tradingview", lambda _user: "key")
        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test")
        app.register_blueprint(oitracker_blueprint.oitracker_bp)
        app.register_blueprint(gex_blueprint.gex_bp)
        client = app.test_client()
        with client.session_transaction() as session:
            session["user"] = "trader"
        return client

    @pytest.mark.parametrize(
        ("route", "fields"),
        [
            ("/oitracker/api/oi-data", ("pcr_oi", "pcr_volume")),
            ("/oitracker/api/maxpain", ("pcr_oi", "pcr_volume")),
            ("/gex/api/gex-data", ("pcr_oi",)),
        ],
    )
    def test_no_ratio_travels_as_null(self, monkeypatch, page, route, fields):
        _serve_chain(monkeypatch, call_oi=NONE, call_volume=NONE)

        reply = page.post(route, json=REQUEST)

        assert reply.status_code == 200, reply.get_data(as_text=True)
        for field in fields:
            assert f'"{field}":null' in reply.get_data(as_text=True).replace(" ", "")


class TestWhatTheAgentIsTold:
    @pytest.fixture
    def toolkit(self, monkeypatch):
        pytest.importorskip("agno", reason="the agent's toolkits need agno")
        from services.agent.tools import ToolContext, viz

        kit = viz.VizToolkit(ToolContext(api_key="key"))
        monkeypatch.setattr(kit, "_deliver", lambda **_chart: True)
        monkeypatch.setattr(
            kit, "service_call", lambda service, **request: service(api_key="key", **request)[1]
        )
        return kit

    def test_the_gex_answer_does_not_name_a_ratio_of_zero(self, monkeypatch, toolkit):
        _serve_chain(monkeypatch, call_oi=NONE)

        answer = toolkit.plot_gamma_exposure(**REQUEST)

        assert "PCR unknown" in answer
        assert "PCR 0" not in answer

    def test_the_gex_answer_names_the_ratio_there_is(self, monkeypatch, toolkit):
        _serve_chain(monkeypatch)

        assert "PCR 0.53." in toolkit.plot_gamma_exposure(**REQUEST)

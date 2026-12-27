"""Brokers that answer a login the way a case says, with no network and no real account.

Each stands in for the broker's side only: the code that checks the answer
(the callback, the account comparisons, the commit) is OpenAlgo's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

#: The keys saved for each broker the suite logs in to. Dhan's carries the
#: client id the trader configured, as ``client_id:::api_key``.
DHAN_CLIENT = "1100000001"
SAVED_KEYS: dict[str, dict[str, str]] = {
    "zerodha": {"api_key": "zerodhaevalkey", "api_secret": "zerodha-eval-secret"},
    "dhan": {"api_key": f"{DHAN_CLIENT}:::dhanevalkey", "api_secret": "dhan-eval-secret"},
    "compositedge": {
        "api_key": "compositedgeevalkey",
        "api_secret": "compositedge-eval-secret",
        "api_key_market": "compositedgeevalmarket",
        "api_secret_market": "compositedge-eval-market-secret",
    },
}


@dataclass
class FakeBrokers:
    """What each broker answers. A case changes a field before the login it drives."""

    token: str = "evals-broker-token-1"
    dhan_account: str = DHAN_CLIENT
    xts_session_account: str = "XT0001"
    xts_feed_account: str = "XT0001"
    exchanged: list[str] = field(default_factory=list)

    def zerodha(self, request_token: str) -> tuple[str | None, str | None]:
        self.exchanged.append(f"zerodha:{request_token}")
        return self.token, None

    def dhan(self, access_token: str) -> tuple[str | None, str | None]:
        self.exchanged.append("dhan")
        return access_token, None

    def unused(self, *_args: Any) -> tuple[None, str]:
        return None, "this broker's login does not go through its auth function here"

    def dhan_token_works(self, _token: str) -> tuple[bool, None]:
        return True, None

    def dhan_client_id(self, _token: str) -> str:
        return self.dhan_account

    def xts_http(self) -> httpx.Client:
        """CompositEdge's interactive API: the session exchange names ``xts_session_account``."""

        def answer(request: httpx.Request) -> httpx.Response:
            if not request.url.path.endswith("/user/session"):
                return httpx.Response(404, json={"type": "error", "message": "not faked"})
            self.exchanged.append("compositedge")
            result = {"token": self.token, "userID": self.xts_session_account}
            return httpx.Response(200, json={"type": "success", "result": result})

        return httpx.Client(transport=httpx.MockTransport(answer))

    def xts_feed(self) -> tuple[str, str, None]:
        return "evals-feed-token", self.xts_feed_account, None

    def zerodha_funds(self, _token: str) -> dict[str, str]:
        return {"availablecash": "100000.00", "collateral": "0.00"}

    def install(self, app: Any) -> None:
        """Make these the brokers' answers for ``app`` and the plugin calls the callback makes."""
        import broker.compositedge.api.auth_api as compositedge_auth
        import broker.dhan.api.funds as dhan_funds
        import broker.zerodha.api.funds as zerodha_funds
        import services.order_update_service as order_updates
        import utils.auth_utils as auth_utils

        app.broker_auth_functions = {
            "zerodha_auth": self.zerodha,
            "dhan_auth": self.dhan,
            "compositedge_auth": compositedge_auth.authenticate_broker,
        }
        dhan_funds.test_auth_token = self.dhan_token_works
        dhan_funds.get_client_id = self.dhan_client_id
        compositedge_auth.get_httpx_client = self.xts_http
        compositedge_auth.get_feed_token = self.xts_feed
        zerodha_funds.get_margin_data = self.zerodha_funds
        auth_utils.start_master_contract_for_login = _no_master_contract
        order_updates.start_order_update_adapter = _no_order_feed

    def reset(self) -> None:
        self.token = "evals-broker-token-1"
        self.dhan_account = DHAN_CLIENT
        self.xts_session_account = self.xts_feed_account = "XT0001"
        self.exchanged.clear()


def _no_master_contract(broker: str) -> str:
    return f"the suite downloads no {broker} symbols"


def _no_order_feed(user_id: str, broker: str) -> bool:
    return False

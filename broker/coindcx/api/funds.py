# CoinDCX funds -> OpenAlgo margin format, reported in USDT (the margin
# currency of CoinDCX futures), spot USDT included.
#
#   POST /exchange/v1/users/balances                spot balances (free + locked)
#   GET /exchange/v1/derivatives/futures/wallets    futures wallets (INR and USDT)
#
# Wallet fields as the docs name them: `balance` is the wallet balance,
# `locked_balance` the margin locked in isolated orders and positions,
# `cross_order_margin` and `cross_user_margin` the margin locked in cross
# margined orders and positions.
#
# CoinDCX reports no realised P&L, so m2mrealized is "0.00". Unrealised P&L is
# computed from open positions against the live futures price.

from broker.coindcx.api.client import CoinDCXError, error_message, private_request
from broker.coindcx.api.order_api import _futures_positions, _spot_balances, attach_prices
from broker.coindcx.mapping.numbers import to_number
from utils.logging import get_logger

logger = get_logger(__name__)

FUNDS_CURRENCY = "USDT"


def get_margin_data(auth_token):
    """Funds in OpenAlgo's margin format, in USDT: the futures wallet plus spot USDT.

    Raises when a wallet cannot be read. Spot INR is not added: it is a different
    currency and the plugin holds no rate to convert it with.
    """
    status, wallets, text = private_request(
        "GET", "/exchange/v1/derivatives/futures/wallets", auth_token
    )
    if status != 200 or not isinstance(wallets, list):
        raise CoinDCXError(
            f"Could not read wallets: {error_message(wallets, status, text)}", status
        )

    wallet = next(
        (
            w
            for w in wallets
            if isinstance(w, dict) and w.get("currency_short_name") == FUNDS_CURRENCY
        ),
        None,
    )
    futures_free = futures_locked = unrealised = 0.0
    if wallet is None:
        # CoinDCX answered, and the account holds no USDT futures wallet (futures
        # never activated or funded): a real zero, not a failed read. Raising made
        # the login's token check fail, so the session could never resume.
        # Currency names only: balances are account data and stay out of logs.
        found = sorted(str(w.get("currency_short_name")) for w in wallets if isinstance(w, dict))
        logger.info(
            "CoinDCX shows no %s futures wallet for this account (wallets: %s)",
            FUNDS_CURRENCY,
            found or "none",
        )
    else:
        balance = to_number(wallet.get("balance"))
        if balance is None:
            raise CoinDCXError(f"The {FUNDS_CURRENCY} wallet reply has no balance")
        futures_free = balance
        futures_locked = sum(
            to_number(wallet.get(k)) or 0.0
            for k in ("locked_balance", "cross_order_margin", "cross_user_margin")
        )
        positions = attach_prices(_futures_positions(auth_token))
        unrealised = sum(
            p["active_pos_n"] * (p["_ltp"] - p["avg_price_n"])
            for p in _numeric_positions(positions)
            if p.get("_ltp") is not None
        )

    spot_free, spot_locked = _spot_usdt(auth_token)
    return {
        "availablecash": f"{futures_free + spot_free:.2f}",
        "collateral": "0.00",
        "m2mrealized": "0.00",
        "m2munrealized": f"{unrealised:.2f}",
        "utiliseddebits": f"{futures_locked + spot_locked:.2f}",
    }


def _spot_usdt(auth_token):
    """(free, locked) spot USDT. `balance` is the free part, `locked_balance` is
    what open orders hold. An account with no USDT line holds none."""
    for b in _spot_balances(auth_token):
        if str(b.get("currency", "")).upper() == FUNDS_CURRENCY:
            free, locked = to_number(b.get("balance")), to_number(b.get("locked_balance"))
            if free is None:
                raise CoinDCXError(f"The spot {FUNDS_CURRENCY} balance reply has no amount")
            return free, locked or 0.0
    return 0.0, 0.0


def _numeric_positions(positions):
    for p in positions:
        qty, avg = to_number(p.get("active_pos")), to_number(p.get("avg_price"))
        if qty and avg is not None:
            yield {**p, "active_pos_n": qty, "avg_price_n": avg}

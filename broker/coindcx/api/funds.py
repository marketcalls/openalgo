# CoinDCX funds -> OpenAlgo margin format, reported in INR like the other Indian
# brokers and Delta Exchange: spot and futures, INR and USDT, added together.
#
#   POST /exchange/v1/users/balances                spot balances (free + locked)
#   GET /exchange/v1/derivatives/futures/wallets    futures wallets (INR and USDT)
#   GET /exchange/ticker                            USDTINR, to value the USDT
#
# Wallet fields as the docs name them: `balance` is the wallet balance,
# `locked_balance` the margin locked in isolated orders and positions,
# `cross_order_margin` and `cross_user_margin` the margin locked in cross
# margined orders and positions.
#
# CoinDCX reports no realised P&L, so m2mrealized is "0.00". Unrealised P&L is
# computed from open futures positions (USDT margined) against the live price.
# Spot coins other than INR and USDT are not valued.

from broker.coindcx.api.client import CoinDCXError, error_message, private_request
from broker.coindcx.api.data import spot_last_price
from broker.coindcx.api.order_api import _futures_positions, _spot_balances, attach_prices
from broker.coindcx.mapping.numbers import to_number
from utils.logging import get_logger

logger = get_logger(__name__)

FUNDS_CURRENCY = "INR"
MARGIN_CURRENCY = "USDT"
RATE_MARKET = "USDTINR"


def get_margin_data(auth_token):
    """Funds in OpenAlgo's margin format, in INR: futures and spot, INR and USDT.

    Raises when a wallet or the USDT rate cannot be read, so a failed read is
    never shown as an empty account.
    """
    status, wallets, text = private_request(
        "GET", "/exchange/v1/derivatives/futures/wallets", auth_token
    )
    if status != 200 or not isinstance(wallets, list):
        raise CoinDCXError(
            f"Could not read wallets: {error_message(wallets, status, text)}", status
        )
    wallets = [w for w in wallets if isinstance(w, dict)]

    free = {FUNDS_CURRENCY: 0.0, MARGIN_CURRENCY: 0.0}
    locked = {FUNDS_CURRENCY: 0.0, MARGIN_CURRENCY: 0.0}
    for wallet in wallets:
        currency = wallet.get("currency_short_name")
        if currency in free:
            wallet_free, wallet_locked = _wallet_amounts(wallet)
            free[currency] += wallet_free
            locked[currency] += wallet_locked
    if not wallets:
        # CoinDCX answered, and the account holds no futures wallet (futures not
        # funded yet): a real zero, not a failed read. Raising made the login's
        # token check fail, so the session could never resume.
        logger.info("CoinDCX shows no futures wallet for this account")

    unrealised = 0.0
    if any(w.get("currency_short_name") == MARGIN_CURRENCY for w in wallets):
        positions = attach_prices(_futures_positions(auth_token))
        unrealised = sum(
            p["active_pos_n"] * (p["_ltp"] - p["avg_price_n"])
            for p in _numeric_positions(positions)
            if p.get("_ltp") is not None
        )

    # Futures orders cannot spend spot balances or the INR wallet.
    futures_available_usdt = free[MARGIN_CURRENCY]
    balances = _spot_balances(auth_token)
    for currency in free:
        spot_free, spot_locked = _spot_amounts(balances, currency)
        free[currency] += spot_free
        locked[currency] += spot_locked

    usdt_total = free[MARGIN_CURRENCY] + locked[MARGIN_CURRENCY] + abs(unrealised)
    rate = spot_last_price(RATE_MARKET) if usdt_total else 0.0
    return {
        "futures_available_usdt": futures_available_usdt,
        "availablecash": f"{free[FUNDS_CURRENCY] + free[MARGIN_CURRENCY] * rate:.2f}",
        "collateral": "0.00",
        "m2mrealized": "0.00",
        "m2munrealized": f"{unrealised * rate:.2f}",
        "utiliseddebits": f"{locked[FUNDS_CURRENCY] + locked[MARGIN_CURRENCY] * rate:.2f}",
    }


def _wallet_amounts(wallet):
    """(free, locked) of one futures wallet."""
    balance = to_number(wallet.get("balance"))
    if balance is None:
        raise CoinDCXError(f"The {wallet.get('currency_short_name')} wallet reply has no balance")
    margin = sum(
        to_number(wallet.get(k)) or 0.0
        for k in ("locked_balance", "cross_order_margin", "cross_user_margin")
    )
    return balance, margin


def _spot_amounts(balances, currency):
    """(free, locked) spot balance of one coin. `balance` is the free part,
    `locked_balance` is what open orders hold. An account with no line holds none."""
    for b in balances:
        if str(b.get("currency", "")).upper() == currency:
            free, locked = to_number(b.get("balance")), to_number(b.get("locked_balance"))
            if free is None:
                raise CoinDCXError(f"The spot {currency} balance reply has no amount")
            return free, locked or 0.0
    return 0.0, 0.0


def _numeric_positions(positions):
    for p in positions:
        qty, avg = to_number(p.get("active_pos")), to_number(p.get("avg_price"))
        if qty and avg is not None:
            yield {**p, "active_pos_n": qty, "avg_price_n": avg}

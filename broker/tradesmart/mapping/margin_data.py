# Mapping OpenAlgo API Request https://openalgo.in/docs
# Mapping TradeSmart (Noren v2) GetOrderMargin API
#
# TradeSmart v2 exposes only a single-order margin calculator (/GetOrderMargin)
# — there is NO basket/multi-leg endpoint in the docs. So the margin path prices
# each leg with GetOrderMargin and sums them (margin_api.py). This forgoes
# spread/hedge netting; if TradeSmart later publishes a basket endpoint, switch
# to the dhan/flattrade basket pattern.

from broker.tradesmart.mapping.transform_data import map_order_type, map_product_type
from database.token_db import get_br_symbol
from utils.logging import get_logger

logger = get_logger(__name__)


def build_order_margin_payload(position, uid=""):
    """Build a /GetOrderMargin payload for a single OpenAlgo position."""
    oa_symbol = position["symbol"]
    exchange = position["exchange"]
    br_symbol = get_br_symbol(oa_symbol, exchange)
    if not br_symbol:
        logger.warning(f"Symbol not found for {oa_symbol} on {exchange}")
        return None
    if "&" in br_symbol:
        br_symbol = br_symbol.replace("&", "%26")

    userid = uid
    return {
        "uid": userid,
        "actid": userid,
        "exch": exchange,
        "tsym": br_symbol,
        "qty": str(int(position["quantity"])),
        "prc": str(position.get("price", 0) or 0),
        "trgprc": str(position.get("trigger_price", 0) or 0),
        "prd": map_product_type(position.get("product", "NRML")),
        "trantype": "B" if position["action"].upper() == "BUY" else "S",
        "prctyp": map_order_type(position.get("pricetype", "MARKET")),
        "rorgqty": "0",
        "rorgprc": "0",
    }


def parse_order_margin(response_data):
    """Extract the required margin (float) from a GetOrderMargin response.

    Returns ``None`` when the broker reports an error, or answers Ok without a
    numeric margin, so the caller reports it instead of a zero margin.
    """
    if not isinstance(response_data, dict) or response_data.get("stat") != "Ok":
        return None
    # Noren single-order margin commonly returns `ordermargin`; fall back to
    # `marginused` if that key is absent.
    raw = response_data.get("ordermargin")
    if raw in (None, ""):
        raw = response_data.get("marginused")
    if raw in (None, ""):
        logger.warning(f"GetOrderMargin answered Ok without a margin: {response_data}")
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning(f"GetOrderMargin returned a margin that is not a number: {raw!r}")
        return None

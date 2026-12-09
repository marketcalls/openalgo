# Mapping OpenAlgo API Request https://openalgo.in/docs
# Mapping Firstock V1 API Parameters https://api.firstock.in/V1/placeOrder

import math
import os
from decimal import Decimal

from database.token_db import get_br_symbol, get_symbol_info
from utils.logging import get_logger
from utils.mpp_slab import (
    calculate_protected_price,
    get_instrument_type_from_symbol,
    get_mpp_percentage,
)
from utils.order_fields import OrderField, map_or_refuse

logger = get_logger(__name__)

SLM_NO_TRIGGER_MESSAGE = (
    "A stop-loss market (SL-M) order needs a trigger price. "
    "Set a trigger price above zero and place the order again."
)


class SLMOrderRefused(ValueError):
    """An SL-M order that cannot be priced; refused before anything is sent."""


def slm_trigger_price(data):
    """Return the SL-M trigger price, refusing an order that has none."""
    try:
        trigger = float(data.get("trigger_price") or 0)
    except (TypeError, ValueError):
        trigger = 0.0
    if not math.isfinite(trigger) or trigger <= 0:
        raise SLMOrderRefused(SLM_NO_TRIGGER_MESSAGE)
    return trigger


def _snap_to_tick(value, tick, direction):
    """Snap to a multiple of ``tick``: "floor" rounds down, "ceil" rounds up."""
    ratio = round(value / tick, 6)  # tame float noise before the floor/ceil
    steps = math.floor(ratio) if direction == "floor" else math.ceil(ratio)
    decimals = max(0, -Decimal(str(tick)).as_tuple().exponent)
    return round(steps * tick, decimals)


def slm_limit_from_trigger(trigger, action, symbol, tick_size):
    """Protective limit for an SL-M sent as SL-LMT, priced off the trigger.

    SELL goes below the trigger and BUY above it, by the MPP slab of the
    trigger price and at least one tick, snapped away from the trigger so
    rounding can never pull it back onto or across the trigger. Same rule as
    broker/dhan and broker/kotak.

    Without a tick size the limit cannot be snapped safely, so the trigger
    itself (already tick-valid) is the limit. A SELL trigger within one tick
    of zero has no valid price below it, so it also keeps the trigger.
    """
    try:
        tick = float(tick_size) if tick_size else 0.0
    except (TypeError, ValueError):
        tick = 0.0
    if not math.isfinite(tick) or tick <= 0:
        return trigger

    instrument_type = get_instrument_type_from_symbol(symbol)
    pct = (get_mpp_percentage(trigger, instrument_type) or 0) / 100.0

    if action == "SELL":
        limit = _snap_to_tick(min(trigger * (1 - pct), trigger - tick), tick, "floor")
        return limit if limit > 0 else trigger
    return _snap_to_tick(max(trigger * (1 + pct), trigger + tick), tick, "ceil")


def _slm_limit(data, action):
    """SL-M -> SL-LMT limit price off the trigger, tick from the master contract.

    Firstock's /getQuote omits the tick size, so the master contract is the
    only source; no quote is fetched for an SL-M.
    """
    trigger = slm_trigger_price(data)
    tick_size = None
    try:
        info = get_symbol_info(data["symbol"], data["exchange"])
        tick_size = getattr(info, "tick_size", None)
    except Exception:
        logger.exception(
            f"SL-M: master contract tick lookup failed for Symbol={data['symbol']}; "
            f"using the trigger as the limit"
        )
    limit = slm_limit_from_trigger(trigger, action, data["symbol"], tick_size)
    logger.info(
        f"MPP SL-M->SL-LMT: Symbol={data['symbol']}, Action={action}, "
        f"Trigger={trigger}, TickSize={tick_size}, Limit={limit}"
    )
    return limit


def transform_data(data, token, auth_token=None):
    """
    Transforms the OpenAlgo API request to Firstock's V1 /placeOrder structure.

    For MARKET orders, applies client-side Market Price Protection (MPP):
    fetch LTP, compute a protected price via the OpenAlgo MPP slab, send LMT.
    SL-M orders are sent as SL-LMT with the limit priced off the trigger
    price, and refused when the trigger price is missing. Also sets mkt_protection="0" so
    Firstock's server-side MPP (V1.7+) is a no-op on the already-protected
    price. Mirrors the pattern in broker/shoonya and broker/flattrade.

    Args:
        data: Order data dictionary (OpenAlgo format).
        token: Instrument token (accepted for signature parity).
        auth_token: Firstock jKey. Required for MARKET MPP — if absent, MARKET
                    flows through unchanged and Firstock's server-side MPP
                    handles it.
    """
    # Derive userId: prefer the apikey supplied in the request, fall back to
    # the BROKER_API_KEY env var (same source place_order_api uses to
    # overwrite userId just before sending). This makes transform_data robust
    # to callers like the close_position endpoint that don't include apikey.
    raw_apikey = data.get("apikey") or os.getenv("BROKER_API_KEY", "")
    userid = raw_apikey.replace("_API", "") if raw_apikey else ""

    # Get broker symbol and handle special characters
    symbol = get_br_symbol(data["symbol"], data["exchange"])
    if symbol and "&" in symbol:
        symbol = symbol.replace("&", "%26")

    # Default values
    price = str(data.get("price", "0"))
    order_type = map_order_type(data["pricetype"])
    action = data["action"].upper()

    # SL-M goes out as SL-LMT priced off the trigger, never the LTP: the limit
    # only matters once the trigger is hit, so pricing it off the LTP put a
    # SELL stop's limit above its trigger (or a BUY stop's below), and the
    # triggered order rested away from the market. Issue #2390.
    if data["pricetype"] == "SL-M":
        price = str(_slm_limit(data, action))
        order_type = "SL-LMT"

    # Apply MPP for MARKET orders, priced off the LTP.
    if data["pricetype"] == "MARKET":
        original_type = data["pricetype"]
        logger.info(
            f"MPP: {original_type} order detected for Symbol={data['symbol']}, "
            f"Exchange={data['exchange']}, Action={action}"
        )
        try:
            if auth_token:
                # Lazy import to avoid circular dependency
                from broker.firstock.api.data import BrokerData

                broker_data = BrokerData(auth_token)
                quote_data = broker_data.get_quotes(data["symbol"], data["exchange"])
                logger.info(
                    f"MPP Quote Response: Symbol={data['symbol']}, Exchange={data['exchange']}, "
                    f"LTP={quote_data.get('ltp')}, Bid={quote_data.get('bid')}, Ask={quote_data.get('ask')}, "
                    f"TickSize={quote_data.get('tick_size')}"
                )

                instrument_type = get_instrument_type_from_symbol(data["symbol"])

                # Firstock's /getQuote response omits tick size, so fetch it
                # from the local master contract DB (same pattern as kotak).
                tick_size = quote_data.get("tick_size")
                if not tick_size:
                    symbol_info = get_symbol_info(data["symbol"], data["exchange"])
                    if symbol_info and symbol_info.tick_size:
                        tick_size = symbol_info.tick_size
                logger.info(
                    f"MPP Symbol Info: InstrumentType={instrument_type}, TickSize={tick_size}"
                )

                ltp = float(quote_data.get("ltp", 0))

                if ltp > 0:
                    protected_price = calculate_protected_price(
                        price=ltp,
                        action=action,
                        symbol=data["symbol"],
                        instrument_type=instrument_type,
                        tick_size=tick_size,
                    )
                    price = str(protected_price)
                    order_type = "LMT"
                    logger.info(
                        f"MPP Conversion Complete: Symbol={data['symbol']}, "
                        f"OrderType={original_type}->{order_type}, FinalPrice={protected_price}"
                    )
                else:
                    logger.warning(
                        f"MPP Warning: LTP is 0 or invalid for Symbol={data['symbol']}, "
                        f"Exchange={data['exchange']}. Proceeding with regular {original_type} order"
                    )
            else:
                logger.warning(
                    f"MPP Warning: No auth token available for Symbol={data['symbol']}. "
                    f"Cannot fetch quotes for MPP adjustment"
                )
        except Exception as e:
            logger.error(
                f"MPP Error: Failed to apply MPP for Symbol={data['symbol']}, "
                f"Exchange={data['exchange']}, Error={str(e)}. Proceeding with regular {original_type} order."
            )

    transaction_type = map_action(action)

    transformed = {
        "userId": userid,
        "exchange": data["exchange"],
        "tradingSymbol": symbol,
        "quantity": str(data["quantity"]),
        "price": price,
        "triggerPrice": str(data.get("trigger_price", "0")),
        "product": map_product_type(data["product"]),
        "transactionType": transaction_type,
        "priceType": order_type,
        "retention": "DAY",
        "mkt_protection": "0",
        "remarks": data.get("strategy", "Place Order"),
    }

    # Log order data without sensitive userId field
    safe_log = {k: v for k, v in transformed.items() if k != "userId"}
    logger.info(f"Transformed order data: {safe_log}")
    return transformed


def transform_modify_order_data(data, token, auth_token=None):
    """
    Transform modify order data to Firstock's V1 /modifyOrder format.

    V1.7 extended server-side MPP to modifyOrder too; for MARKET/SL-M we
    attempt the same client-side MARKET -> LMT / SL-M -> SL-LMT conversion
    used by transform_data so the price is owned by OpenAlgo. When we can't
    safely determine direction (action missing — modify requests often omit
    it) we skip client-side MPP and let Firstock's server-side MPP handle it
    using the original order's direction (which the broker knows).

    Expects data["symbol"] to be in OpenAlgo format; the broker symbol is
    derived locally via get_br_symbol.
    """
    oa_symbol = data["symbol"]
    exchange = data["exchange"]

    # Derive broker symbol for the outbound payload; handle & escaping.
    broker_symbol = get_br_symbol(oa_symbol, exchange) or oa_symbol
    if broker_symbol and "&" in broker_symbol:
        broker_symbol = broker_symbol.replace("&", "%26")

    price = str(data.get("price", "0"))
    order_type = map_order_type(data["pricetype"])

    # Do NOT default action — modify orders often omit it, and guessing
    # BUY would apply the wrong MPP direction to SELL modifications.
    action_raw = data.get("action")
    action = action_raw.upper() if action_raw else None

    # mkt_protection defaults to "0" for priced orders (LMT/SL-LMT). If the
    # order lands as MKT/SL-MKT (either because MPP was skipped or fell back),
    # V1.7 requires mkt_protection > 0 — set it to "1" (1%) in that branch.
    mkt_protection = "0"

    if data["pricetype"] in ("MARKET", "SL-M"):
        original_type = data["pricetype"]
        logger.info(
            f"Modify MPP: {original_type} detected for Symbol={oa_symbol}, "
            f"Exchange={exchange}, Action={action_raw!r}"
        )

        if not action:
            # Can't safely pick MPP direction without action. Let Firstock's
            # server-side MPP (V1.7+) handle it using the order's true side.
            logger.info(
                f"Modify MPP: action missing for {oa_symbol}; deferring to "
                f"server-side MPP with mkt_protection=1"
            )
            mkt_protection = "1"
        elif original_type == "SL-M":
            # Priced off the trigger, as in transform_data (issue #2390).
            price = str(_slm_limit(data, action))
            order_type = "SL-LMT"
        else:
            try:
                if auth_token:
                    from broker.firstock.api.data import BrokerData

                    broker_data = BrokerData(auth_token)
                    quote_data = broker_data.get_quotes(oa_symbol, exchange)
                    instrument_type = get_instrument_type_from_symbol(oa_symbol)

                    # Firstock's /getQuote response omits tick size, so fetch
                    # it from the local master contract DB (kotak pattern).
                    tick_size = quote_data.get("tick_size")
                    if not tick_size:
                        symbol_info = get_symbol_info(oa_symbol, exchange)
                        if symbol_info and symbol_info.tick_size:
                            tick_size = symbol_info.tick_size

                    ltp = float(quote_data.get("ltp", 0))

                    if ltp > 0:
                        protected_price = calculate_protected_price(
                            price=ltp,
                            action=action,
                            symbol=oa_symbol,
                            instrument_type=instrument_type,
                            tick_size=tick_size,
                        )
                        price = str(protected_price)
                        order_type = "LMT"
                        logger.info(
                            f"Modify MPP Conversion Complete: {original_type}->"
                            f"{order_type}, FinalPrice={protected_price}"
                        )
                    else:
                        logger.warning(
                            f"Modify MPP Warning: LTP<=0 for Symbol={oa_symbol}; "
                            f"sending {original_type} with mkt_protection=1"
                        )
                        mkt_protection = "1"
                else:
                    logger.warning(
                        f"Modify MPP Warning: No auth token for Symbol={oa_symbol}; "
                        f"sending {original_type} with mkt_protection=1"
                    )
                    mkt_protection = "1"
            except Exception as e:
                logger.error(
                    f"Modify MPP Error: Symbol={oa_symbol}, Error={str(e)}. "
                    f"Sending {original_type} with mkt_protection=1"
                )
                mkt_protection = "1"

    result = {
        "exchange": exchange,
        "orderNumber": data["orderid"],
        "priceType": order_type,
        "price": price,
        "quantity": str(data["quantity"]),
        "tradingSymbol": broker_symbol,
        "triggerPrice": str(data.get("trigger_price", "0")),
        "retention": "DAY",
        "mkt_protection": mkt_protection,
    }

    # product is optional on modify but included when supplied so V1 accepts
    # product changes (e.g. MIS -> CNC) alongside price/qty edits.
    if data.get("product"):
        result["product"] = map_product_type(data["product"])

    return result


def map_order_type(pricetype):
    """
    Maps the OpenAlgo pricetype to Firstock's order type.
    """
    order_type_mapping = {"MARKET": "MKT", "LIMIT": "LMT", "SL": "SL-LMT", "SL-M": "SL-MKT"}
    return map_or_refuse(order_type_mapping, pricetype, OrderField.PRICE_TYPE)


def map_product_type(product):
    """
    Maps the OpenAlgo product type to Firstock's product type.
    """
    product_type_mapping = {"CNC": "C", "NRML": "M", "MIS": "I"}
    return map_or_refuse(product_type_mapping, product, OrderField.PRODUCT)


def map_action(action: str) -> str:
    """Map OpenAlgo BUY/SELL to the broker's B/S, or refuse the order."""
    return map_or_refuse({"BUY": "B", "SELL": "S"}, action, OrderField.ACTION)


def reverse_map_product_type(product):
    """
    Maps Firstock's product type to OpenAlgo product type.
    """
    reverse_product_type_mapping = {"C": "CNC", "M": "NRML", "I": "MIS"}
    return reverse_product_type_mapping.get(product, "MIS")  # Default to MIS if not found

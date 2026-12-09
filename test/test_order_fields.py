"""An order field a broker plugin cannot map is refused, never defaulted (#2389, #689)."""

import pytest

from utils.order_fields import (
    OrderField,
    UnsupportedOrderField,
    map_or_refuse,
    refused_order_reply,
    watch_for_refused_order_fields,
)

ORDER_TYPES = {"MARKET": "MKT", "LIMIT": "L", "SL": "SL", "SL-M": "SL-M"}


def test_a_known_value_maps():
    assert map_or_refuse(ORDER_TYPES, "SL-M", OrderField.PRICE_TYPE) == "SL-M"


@pytest.mark.parametrize("value", ["STOPLOSS", "sl-m", "", None, ["SL"]])
def test_an_unknown_value_is_refused_not_defaulted(value):
    with pytest.raises(UnsupportedOrderField) as refused:
        map_or_refuse(ORDER_TYPES, value, OrderField.PRICE_TYPE)
    assert refused.value.field is OrderField.PRICE_TYPE
    assert refused.value.value == value
    assert not refused.value.declared


def test_the_refusal_is_a_value_error_for_plugins_that_catch_one():
    with pytest.raises(ValueError, match="nothing was sent"):
        map_or_refuse(ORDER_TYPES, "STOPLOSS", OrderField.PRICE_TYPE)


def test_the_sentence_names_the_broker_and_what_to_use():
    with pytest.raises(UnsupportedOrderField) as refused:
        map_or_refuse(ORDER_TYPES, "STOPLOSS", OrderField.PRICE_TYPE)
    assert refused.value.message_for("zerodha") == (
        "Zerodha does not support the order type STOPLOSS for this order, so nothing "
        "was sent. Use MARKET, LIMIT, SL or SL-M."
    )
    assert str(refused.value).startswith("This broker does not support the order type STOPLOSS")


def test_a_missing_value_says_so():
    with pytest.raises(UnsupportedOrderField) as refused:
        map_or_refuse({"BUY": "B", "SELL": "S"}, "", OrderField.ACTION)
    assert refused.value.message_for("shoonya") == (
        "The order has no action, so nothing was sent. Use BUY or SELL."
    )


def test_a_declared_refusal_carries_the_broker_reason():
    reason = "Place this order in the broker's app."
    with pytest.raises(UnsupportedOrderField) as refused:
        map_or_refuse({"CNC": "C", "MIS": "I"}, "NRML", OrderField.PRODUCT, {"NRML": reason})
    assert refused.value.declared
    assert refused.value.message_for(None) == (
        f"This broker does not support the product NRML for this order, so nothing was sent. {reason}"
    )


def test_the_reply_is_an_error_body():
    with pytest.raises(UnsupportedOrderField) as refused:
        map_or_refuse(ORDER_TYPES, "STOPLOSS", OrderField.PRICE_TYPE)
    assert refused_order_reply(refused.value, "dhan") == {
        "status": "error",
        "message": refused.value.message_for("dhan"),
    }


def test_a_refusal_a_plugin_swallows_is_still_seen_by_the_watcher():
    def plugin_that_catches_everything():
        try:
            map_or_refuse(ORDER_TYPES, "STOPLOSS", OrderField.PRICE_TYPE)
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": f"General error: {e}"}
        return {"status": "success"}

    with watch_for_refused_order_fields() as refused:
        assert plugin_that_catches_everything()["status"] == "error"
    assert [r.value for r in refused] == ["STOPLOSS"]


def test_nothing_is_recorded_outside_a_watch_and_watches_nest():
    with pytest.raises(UnsupportedOrderField):
        map_or_refuse(ORDER_TYPES, "A", OrderField.PRICE_TYPE)
    with watch_for_refused_order_fields() as outer:
        with watch_for_refused_order_fields() as inner, pytest.raises(UnsupportedOrderField):
            map_or_refuse(ORDER_TYPES, "B", OrderField.PRICE_TYPE)
        with pytest.raises(UnsupportedOrderField):
            map_or_refuse(ORDER_TYPES, "C", OrderField.PRICE_TYPE)
    assert [r.value for r in inner] == ["B"]
    assert [r.value for r in outer] == ["C"]
